"""Serving the display to a browser, and taking keys back from one.

The half of the web interface that knows about HTTP. `feed.py` holds the events
and the queues; this turns one of those queues into a stream a browser can read
and turns a browser's key press into something the receive loop will act on.

Nothing here touches collector state. A request thread may read from a feed
queue and it may put a key, an ask or a flow store lookup on a queue, and
beyond its own tab's subscription, which it takes, gives back and sets the
filter of under the feed's lock, that is the whole of its authority.
Everything that changes what the collector is doing, and everything that
reads what it has counted or stored, happens on the receive thread, which
drains the queues between datagrams: the existing dispatch in `Controls`
stays the one place a key means anything, `detail.report` is called where the
tally is safe to read, and the flow store is read where its connection was
opened.

A search of the stored flows is the one amendment to that. Its request thread
reads the store, through a read-only connection it opens for that one search
and closes after it, because a walk that may take seconds would otherwise
hold the receive loop for as long. It still reads nothing the collector has
counted, prints nothing, and decides nothing about what a row looks like: the
records it found go to the receive thread on a queue, and the rows come back
drawn.

Nothing here prints, either, and that rule is stricter than it sounds.
`sticky.py` and `statusbar.py` manage a scroll region on the terminal, and a
line written from another thread lands inside it and corrupts both. That is why
`log_message` below is silenced rather than merely quietened: the default
implementation of `BaseHTTPRequestHandler` writes a line to stderr per request,
which on a terminal running the status bar would be a mess appearing at random.

## What stops this being a hole in the machine

The data here is a live map of who on this network talked to whom, with the
names of local machines attached, and after the control route it can also turn
on active mDNS and NetBIOS probing. So the defaults are closed and the checks
are not optional.

- **Loopback unless asked otherwise.** `--web-bind` is a separate flag from
  `--web`, and anything that is not a loopback address is warned about in as
  many words, cleartext included.
- **A token in the path.** Not a cookie and not a query string. Nothing about
  the request carries ambient authority, so a page on some other origin has
  nothing to forge a request with, and the page loads no external resource so
  there is no referer header to leak the path through.
- **A `Host` check on every request, comparing names under a loopback
  bind.** This is what stops DNS rebinding, which is the attack that matters
  against anything listening on loopback: there the view answers to the
  address a connection arrived on, to `localhost`, and to a name only when
  `--web-host` or `--web-url` gave it. Under a routable bind the LAN reaches
  the view directly and the token is its guard, so any name is accepted
  unless one of those narrows it, which is the rule Jupyter, Syncthing and
  Ollama each settled on. See `host_allowed` for why comparing against the
  bound address is not enough, and `hosts_restricted` for where the rule is
  decided. The name from `--web-url` is the one name accepted without this
  server's port, for the reason on `public_host`.
- **An `Origin` check on every route a browser posts to**, refusing a request
  that names an origin other than this one. The one from `--web-url` is the
  only origin it takes that may say https, and only exactly as given.
- **Ten routes and no eleventh.** The page, the stream, the flags font, the
  control route, the one that answers a question about a flow, the one that
  sets a tab's filter, the one that looks back through stored flows for a
  tab scrolling up, the search page and the one it searches them with, and
  `ping`, which answers with a status and nothing else so that a page whose
  stream was refused can tell a collector restarting from one that no
  longer knows its token. No directory listing, no file handler, nothing
  that turns part of a request into a path on disk. The two pages and the
  font are read once at startup and live in memory. The one path a search
  opens is the flow store's, which the collector was started with and no
  request can name.
- **A cap on connected browsers.** Each stream holds a thread for as long as
  the tab is open, so the count is bounded rather than left to whoever is
  opening tabs. That cap covers the stream only, which is why there is also
  a timeout on reading a request: without one, a connection that promises a
  body and never sends it parks a thread the cap knows nothing about.
"""

import argparse
import base64
import datetime
import hashlib
import hmac
import ipaddress
import json
import os
import queue
import re
import secrets
import select
import socket
import sqlite3
import threading
import time
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import search

# Echoes the collector's own 2055, which is the whole argument for it: somebody
# who remembers the port flows arrive on can guess the port they are served on.
DEFAULT_WEB_PORT = 2056

# How many browsers may watch at once. Each one holds a thread for as long as
# its tab is open, so this is a thread count as much as an audience. Four is
# generous for a thing meant to be watched by the person who started it, and
# the point of the cap is that a probe cannot turn a tab into a thread farm.
MAX_CLIENTS = 4

# Seconds between comment frames on an idle stream. Without them a stream that
# has nothing to say is indistinguishable from one whose far end has gone away,
# and neither the browser nor anything between the two would notice for hours.
HEARTBEAT = 15.0

# How long a watcher waits before looking around. Short, because this is
# also how quickly a closed tab gives its place back, and a cap that stays
# full of connections nobody is on the other end of is worse than no cap.
POLL = 1.0

# Key presses allowed to queue up before the receive loop gets round to them.
# Reached only by a browser sending faster than the loop turns, which is a
# script rather than a person, so the limit exists to bound memory rather than
# to serve anybody.
KEY_QUEUE_MAX = 64

# Questions about a flow allowed to queue up before the receive loop answers
# them. Smaller than the key cap because an ask costs the receive loop real
# work, where a key costs it a dispatch: the report walks an endpoint's tables
# twice and a pair's once. A dialog refreshing on a clock in four browsers is
# four of these every few seconds, so sixteen is a long way past a person and
# a long way short of a way to keep the collector busy.
ASK_QUEUE_MAX = 16

# Refused origins allowed to wait for the receive loop to report them. A
# request has to carry the token before its origin is looked at, so only
# somebody holding the URL can add to this, but that includes a watcher given
# a --web-readonly one, which is why how many are printed one by one is
# limited separately, by `cli.OriginReports`. A page behind a misconfigured
# proxy refreshing a dialog in four tabs is a handful between two turns of the
# loop; past this many the rest are counted rather than kept, and the count is
# reported in their place.
ORIGIN_NOTICE_MAX = 32

# How much of a refused request's Origin and Host is kept for the report. More
# than the report prints, so that it can still say the header ran on.
WIRE_KEPT = 256

# How many stored flows a tab back from the background is replayed, at most,
# before it is put on the live stream.
RESTORE_MAX = 4000

# How many stored flows one answer to a scroll up carries, and how many rows
# the search for them may read. The first is a screenful or so several times
# over, enough that a reader scrolling up sees the page grow rather than
# stutter, and small enough that building the rows holds the receive loop
# for milliseconds. The second bounds a filtered search, which has to read a
# row to know whether it counts and could otherwise walk the whole file for a
# term that matches nothing; where it runs out the page is handed the cursor
# and asks again.
HISTORY_ROWS = 500
HISTORY_SCAN = RESTORE_MAX

# Lookups in the flow store a request thread may have waiting for the receive
# loop: a replay for a tab back from the background, or older rows for one
# scrolling up. Two per watcher, since a tab can have one of each in flight,
# and the rest is room for a tab that asked and went away before the loop came
# round, whose entry then names a client nothing will ever send to. Past this
# a replay is skipped and the tab put straight on the live stream, and a
# scroll up is refused and tried again by the page.
LOOKUP_QUEUE_MAX = 3 * MAX_CLIENTS

# How many stored flows one search answer carries. The figure `HISTORY_ROWS`
# is, for the reason it is: it is what the receive thread draws, and drawing
# it holds that loop for milliseconds.
SEARCH_ROWS = 500

# Seconds a search may walk the store before it stops and says how far it
# got. The walk runs on the request thread and looks at the clock between
# rows, so this bounds how long one browser holds the search slot, and the
# answer it then gives carries a cursor to keep searching from.
SEARCH_BUDGET = 5.0

# Seconds a request thread waits for the receive loop to draw the rows it
# found. That loop comes round at least four times a second on a silent
# network, so a loop that has not come round in this long is a collector on
# its way down, and the browser is told so rather than kept waiting.
SEARCH_WAIT = 5.0

# Searches allowed to wait for the receive loop. Only one runs at a time, so
# one place is for it and the other is for a search whose request thread gave
# up waiting before the loop came round to it, which the loop then skips.
SEARCH_QUEUE_MAX = 2

# The most a stored flow's ingest id may be, which is the most SQLite stores
# in an integer column. A cursor naming a larger one is not a cursor this
# collector gave, and binding it raises OverflowError, which is not an
# `sqlite3.Error` and would escape the handler.
INGEST_ID_MAX = 2 ** 63 - 1

# The latest time a cursor may name: 2 January 3000 UTC. Converting a time to
# the local clock raises inside `datetime` on Windows a little past the year
# 3000, and before 1970, so a cursor's times are held to a range every
# platform converts, and checked before anything converts them.
#
# A day past the year rather than the year's end, because the bound a first
# page resolved comes back in its cursor, and a To box is read in local time.
# Its last minute, 2999-12-31T23:59, is after 1 January 3000 UTC anywhere west
# of UTC, by up to twelve hours, and a To is read as the end of its minute, so
# the latest bound a box resolves to is just under 32503723200. Held to the
# year's end, the first page took it and its continue was refused. A day on
# is clear of every zone and still well inside what Windows converts.
CURSOR_TIME_MAX = 32503766400

# The words a search is answered with when it cannot be. The page shows them
# as they are and writes none of its own.
NOT_A_SEARCH = "that is not a search this collector takes"
NOT_AN_ADDRESS = "an address is one IPv4 or IPv6 address"
NOT_A_PORT = "a port is a whole number from 0 to 65535"
NOT_AN_ORDER = "an order is newest or oldest"
NOT_OUR_CURSOR = "that is not a cursor this collector gave"
NOT_A_TIME = "a time is written YYYY-MM-DDTHH:MM"
SEARCH_BUSY = "Another search is running. Try again in a moment."
SEARCH_UNREADABLE = "The flow history could not be read."
SEARCH_LATE = "The collector did not answer in time."

# How often the details dialog asks the collector for its figures again, in
# seconds, and 0 for not at all. Five is short enough that a dialog left open
# on a live conversation is watching it rather than reading a snapshot, and
# long enough that the answer has changed by the time it arrives.
DEFAULT_DETAIL_REFRESH = 5.0

# How large a request body may be. A control message is a few dozen bytes;
# anything bigger than this is not a browser pressing a key.
BODY_MAX = 4096

# The longest filter term a browser may set. A hostname is at most 253
# characters and everything else a flow can be matched on is far shorter, so a
# longer term could match nothing, and the term is said back to the page.
FILTER_MAX = 255

# How long a connection may take to say what it wants before it is dropped.
#
# Bounding the body by size is not enough: a client that promises four kilobytes
# and then sends nothing parks the thread reading it, and since that read now
# happens before the token is checked, so that a refusal can be delivered rather
# than reset, it parks it without any credential at all. ThreadingHTTPServer
# starts a thread per connection and caps nothing, and MAX_CLIENTS bounds only
# the stream, so a handful of those connections would be a thread farm.
#
# Generous, because on loopback a real request is finished in a millisecond and
# this only ever has to be longer than a network hiccup. It covers the request
# line and headers too, which http.server reads with no limit of its own.
REQUEST_TIMEOUT = 10.0

# How much room the endpoint columns get when the cells are bound for a
# browser. The terminal's forty is what it needs to hold an address, a port,
# a service name and a hostname beside each other; a page has no such
# constraint, so a long name reaches it whole rather than trimmed to an
# ellipsis somebody cannot expand.
WEB_ENDPOINT_WIDTH = 96

PAGE_FILE = "web.html"

# The second page, which searches the stored flows. Served only where there is
# a store to search, and loaded at startup whether or not there is one, so
# that a wheel built without it stops every run with --web rather than only
# the runs somebody happens to search from.
SEARCH_PAGE_FILE = "search.html"

# What every page shares, kept once and spliced into each when it is loaded.
# The live page and the search page draw rows with the same colour converter,
# the same base style and the same flags font, and two copies of those would
# be two things to keep in step with nothing failing when they drifted. A
# page names where each goes with a marker inside its own inline block, so
# it is still served as one file with one style and one script, and the
# content security policy is hashed from the assembled text, which is the
# text a browser is handed.
SHARED_STYLE_FILE = "web-shared.css"
SHARED_SCRIPT_FILE = "web-shared.js"
SHARED_STYLE_MARK = "/*@shared-style@*/"
SHARED_SCRIPT_MARK = "/*@shared-script@*/"
_MARKS = re.compile(re.escape(SHARED_STYLE_MARK) + "|"
                    + re.escape(SHARED_SCRIPT_MARK))

# The flags font, and the one file this interface serves that is not a page.
#
# Each page is otherwise served as a single file on purpose, and this is the
# exception it is worth making. A country flag is two regional indicator
# letters and no monospace font has a glyph for the pair, so the browser falls
# back to whatever emoji font the machine has: Windows has none that draws a
# flag, by a decision that has held for a decade, so Chrome and Edge there
# draw the two letters in boxes and nothing about the page could change it.
# Shipping 78 KB of colour vector flags is what makes the browser view show
# the same thing on every machine, which is the whole point of it being a
# mirror of the terminal rather than a second display with its own ideas.
#
# `flags-licence` beside it says where the font came from and under what
# terms, and has to stay in the wheel with it: the artwork is CC BY 4.0, which
# asks for the credit to travel with the material.
FONT_FILE = "flags.woff2"

# A year, and immutable. The font is part of the release rather than part of
# the run: it cannot change while a process is alive, and a new one arrives
# only with a new version of this package, under a URL whose token has changed
# too. Everything else this interface serves is `no-store`, which is right for
# a live view and wrong for eighty kilobytes that never change.
FONT_CACHE = "public, max-age=31536000, immutable"

# The inline script and style, pulled out of the page so their hashes can go in
# the content security policy. Non-greedy, and anchored on the closing tag of
# whichever of the two it matched, so the two blocks cannot run together.
_INLINE = re.compile(r"<(script|style)\b[^>]*>(.*?)</\1>", re.S | re.I)


def splice(page, style, script, name="the page"):
    """`page` with the shared style and script put where its markers are.

    Each marker has to be there exactly once. A missing one is a page served
    without the converter, and a doubled one a page with two of it, and in
    either case the browser says nothing, so both are refused here, at
    startup, where somebody will see it. The markers are counted in the page
    before anything goes in, and replaced in one pass with a function, so that
    neither what the shared files contain nor the backslashes all through the
    converter's pattern are ever read as anything but text. `name` is what
    the refusal calls the page, since there is more than one to be wrong.
    """
    for mark in (SHARED_STYLE_MARK, SHARED_SCRIPT_MARK):
        if page.count(mark) != 1:
            raise ValueError("%s holds %s %d times rather than once"
                             % (name, mark, page.count(mark)))
    shared = {SHARED_STYLE_MARK: style, SHARED_SCRIPT_MARK: script}
    return _MARKS.sub(lambda match: shared[match.group(0)], page)


def _packaged(name):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def load_page(name=PAGE_FILE):
    """A page, read once from the package with the shared code spliced in.

    Read at startup rather than per request, so that no part of a request ever
    turns into a path on disk. A missing file, the page or either shared one,
    is worth saying something about rather than serving an error to a
    browser: it means the wheel was built without the data file listed, which
    is a packaging mistake and looks like nothing else.
    """
    return splice(_packaged(name), _packaged(SHARED_STYLE_FILE),
                  _packaged(SHARED_SCRIPT_FILE), name=name)


def load_font():
    """The flags font, read once from the package, or None if it is not there.

    A missing font is not an error and must not be one. It means a wheel built
    without the file listed as package data, and what it costs is that a
    browser with no flag font of its own draws the two letters instead, which
    is exactly what it drew before this was shipped. The page asks for the
    font, is answered 404, and carries on.

    Bytes rather than text, and held rather than opened per request, so that
    nothing a request carries ever turns into a path on disk.
    """
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), FONT_FILE)
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError:
        return None


def content_policy(page):
    """A policy naming the hashes of exactly what this page contains.

    The page never changes once it is loaded, so its inline script and style
    can be hashed once here and the header is a constant for the life of the
    process. That buys the same protection a nonce would without templating a
    response per request, and it means the policy cannot drift from the page:
    edit the script and the hash follows it.
    """
    digests = {"script": [], "style": []}
    for tag, body in _INLINE.findall(page):
        digest = hashlib.sha256(body.encode("utf-8")).digest()
        digests[tag.lower()].append(
            "'sha256-%s'" % base64.b64encode(digest).decode("ascii"))
    return "; ".join([
        "default-src 'none'",
        "script-src " + (" ".join(digests["script"]) or "'none'"),
        "style-src " + (" ".join(digests["style"]) or "'none'"),
        # The stream and the control route, and nothing else anywhere.
        "connect-src 'self'",
        "img-src 'none'",
        # The flags font, which this interface serves itself. Nothing else:
        # 'self' is the token-guarded route below and is not the internet.
        "font-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ])


# Spaces at the end of a cell, counting any escape sequences after them as
# still being the end. See `unpad`.
_TRAILING_PAD = re.compile(r" +(?=(?:\033\[[0-9;]*m)*$)")


def unpad(cell):
    """A painted cell with the padding a terminal needed taken back off.

    `row_cells` pads every cell out to its column, because padding is how a
    terminal makes a column. A browser makes one with a table, so here the
    padding is dead weight twice over: a hundred characters of it per flow on
    the wire, and a column that ends up as wide as the padding rather than as
    wide as what is in it.

    Taking it off is not `rstrip`, and that is the whole reason this exists. A
    coloured cell ends in its reset escape with the padding in front of that,
    so anything anchored at the end of the string finds no whitespace there and
    removes nothing. Which is why the browser's DESTINATION column used to be
    ninety-six characters wide while SOURCE, the one cell deliberately left
    uncoloured, was the width of its contents.
    """
    return _TRAILING_PAD.sub("", cell)


def host_allowed(header, local_addr, port, names=(), restricted=True):
    """Whether a `Host` header may talk to a server bound at this address.

    Comparing against the address the socket was bound to is the obvious rule
    and it is wrong twice over. People type `localhost` while the code bound
    `127.0.0.1`, and a literal comparison turns them away. Bind to `0.0.0.0`
    and the bound address matches no `Host` header that will ever arrive, so
    every request fails.

    What works is to compare against the address this particular connection
    arrived on, which `getsockname` gives even under a wildcard bind, and to
    accept `localhost` alongside it when that address is a loopback one. Every
    other name is refused, and that is the part doing the work: rebinding an
    address into a name is the whole of the DNS rebinding attack, so a server
    that answers to no name except `localhost` cannot be rebound into.

    `names` is what `--web-host` gave, with the name from `--web-url` after
    them, lowercased: the names this machine goes by, which a browser on
    another machine puts in the header in place of the address. Accepting
    them does not reopen the hole. Rebinding works by pointing a name the
    attacker controls at this address, and a name the operator typed on the
    command line is, by construction, not one of those. What it does mean is
    that the operator is trusted to list only names that are theirs.

    `restricted` is False under a routable bind with no names given, and then
    every name passes once the port has. Rebinding is an attack on what only
    loopback can reach: a routable bind is reachable by the LAN directly and
    the token is its guard, so refusing names there buys little and costs
    the ordinary case of opening the view by this machine's name. The port
    is still checked, because a Host naming another port is not something a
    browser sends. `hosts_restricted` is where the decision is made, once per
    bind and never per connection.
    """
    name = split_host(header, port)
    if name is None:
        return False
    if not restricted:
        return True
    name = name.lower()
    if name == str(local_addr).lower():
        return True
    if name in names:
        return True
    if name in ("localhost", "localhost.localdomain"):
        try:
            return ipaddress.ip_address(local_addr).is_loopback
        except ValueError:
            return False
    return False


def split_host(header, port):
    """The host part of a `Host` header, or None if it is not one a browser
    would send to this port.

    A browser writes `name:port`, `[v6]:port`, or the name alone when the
    port is the default for the scheme, which is what somebody who bound
    --web-port 80 will see. Anything else is refused here rather than left
    for the name comparison to reject, because in the open case there is no
    name comparison: a suffix that is not digits, a port that is not this
    one, a bare name against a port a browser would not have omitted, or a
    colon inside an unbracketed name, which an IPv6 literal must not be sent
    without its brackets, all answer None. The brackets come off the literal
    on the way out, so that what is returned compares directly with a bound
    address or a name from --web-host.
    """
    if not header:
        return None
    name = header.strip()
    if name.startswith("["):
        close = name.find("]")
        if close < 0:
            return None
        literal, rest = name[1:close], name[close + 1:]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return None
            if rest[1:] != str(port):
                return None
        elif port != 80:
            return None
        return literal or None
    head, colon, tail = name.partition(":")
    if colon:
        if not tail.isdigit() or tail != str(port):
            return None
    elif port != 80:
        return None
    return head or None


def port_named(header):
    """The port a `Host` header names, or None if it names none this can read.

    Written for the diagnostic rather than for the check. `split_host` already
    refuses a header naming the wrong port, and refuses it in the same breath
    as everything else it refuses, so by the time anybody wants to know which
    port was asked for the answer has been thrown away. This gets it back, and
    is deliberately no part of deciding anything: a header this reads a port
    out of is refused exactly as it was before.
    """
    if not header:
        return None
    name = header.strip()
    if name.startswith("["):
        close = name.find("]")
        if close < 0:
            return None
        rest = name[close + 1:]
        if not rest.startswith(":"):
            return None
        tail = rest[1:]
    else:
        _name, colon, tail = name.partition(":")
        if not colon:
            return None
    if not tail.isdigit():
        return None
    try:
        # isdigit() is true of characters int() will not take, a superscript
        # two among them, so the conversion is still allowed to fail.
        return int(tail)
    except ValueError:
        return None


def origin_allowed(origin, local_addr, port, names=(), host=None, public=None):
    """Whether an `Origin` header names this server.

    Beside `host_allowed` and testable the same way, because the two are the
    same kind of rule and the same kind of thing goes wrong with them. A name
    given with `--web-host` is accepted here as well, since a browser that
    reached the page by that name sends it back as the origin of every key
    press, and a name that opened the page but could not press a key would
    be a view and not the interface.

    `host` is the request's own `Host` header, passed only in the open case,
    when the view answered to whatever name the request carried. The origin
    then has to be that name and nothing else, so a page opened by any name
    can press keys and a page on any other origin cannot. It is text off the
    wire, decoded as latin-1, and it goes into `compare_digest`, so it gets
    the same ascii check the origin does.

    The portless candidates are not decoration. A browser leaves the port out
    of an Origin when it is the default for the scheme, so without them a
    collector on port 80 would refuse every key press it was ever sent. And the
    ascii check is the same trap as the one in the path: `compare_digest`
    refuses a non-ascii `str` by raising rather than by returning False, and
    every header here arrives decoded as latin-1.

    `public` is the origin `--web-url` gave, already in the form a browser
    writes one. It is the only candidate here that may say https, because it
    is the only address this server is told is behind something that speaks
    it, and it is accepted whichever of the two cases above applies.
    """
    if not origin or not origin.isascii():
        return False
    for candidate in origin_candidates(local_addr, port, names, host, public):
        if hmac.compare_digest(origin, candidate):
            return True
    return False


def origin_candidates(local_addr, port, names=(), host=None, public=None):
    """Every origin `origin_allowed` takes, in the order it tries them.

    A function of its own so that the check and the line explaining a refusal
    of it read the one list: a note that described the rule in other words
    would be a second statement of it, free to drift from what is enforced.
    A `host` that is not ascii adds no candidate of its own, for the reason
    the ascii check on an origin exists, and every other candidate is ascii
    already: an address, `localhost`, and names `web_host_arg` and
    `web_url_arg` have been through.
    """
    candidates = [public] if public is not None else []
    if host is not None:
        if not host.isascii():
            return candidates
        host = host.strip()
        candidates.append("http://%s" % host)
        if port == 80 and host.endswith(":80"):
            # A browser leaves the default port out of an Origin even when
            # the Host it sent spelt it out.
            candidates.append("http://%s" % host[:-3])
    else:
        # Bracketed when it is IPv6, as a browser writes it in an Origin.
        # Unbracketed, a view reached directly by such an address took every
        # key press as coming from somewhere else.
        candidates += ["http://%s:%d" % (in_url(str(local_addr)), port),
                       "http://localhost:%d" % port]
        candidates += ["http://%s:%d" % (in_url(name), port)
                       for name in names]
        if port == 80:
            candidates += ["http://%s" % in_url(str(local_addr)),
                           "http://localhost"]
            candidates += ["http://%s" % in_url(name) for name in names]
    return candidates


def in_url(name):
    """A host as it is written inside a URL, which for IPv6 means brackets."""
    return "[%s]" % name if ":" in name else name


def is_loopback(addr):
    """Whether an address is one only this machine can reach."""
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def hosts_restricted(bound_addr, hosts):
    """Whether the Host check compares names, decided once per bind.

    Under a loopback bind it does, because loopback is what a DNS rebinding
    page can reach that nothing else can. Under a routable bind the LAN
    already reaches the view directly and the token is what guards it, so
    names are not compared unless `--web-host` or `--web-url` gave some, in
    which case they are the only names allowed. Jupyter, Syncthing and Ollama
    each arrived at this rule separately. It is decided from the address that
    was bound and never from the address a connection arrived on, so that a
    wildcard bind answers the same way on every interface.
    """
    return is_loopback(bound_addr) or bool(hosts)


def in_container():
    """Whether this process is running inside a container.

    Three markers, because three runtimes leave different ones behind: Docker
    writes /.dockerenv, Podman writes /run/.containerenv, and both podman and
    systemd-nspawn set $container. None is guaranteed and none is a standard,
    so this answers "almost certainly yes" or "as far as anything here can
    tell, no".

    It decides which advice gets printed and nothing else. A wrong answer
    changes a sentence; it never changes what is bound. That is what makes a
    guess acceptable here when it would not be elsewhere.
    """
    if os.environ.get("container"):
        return True
    return any(os.path.exists(path) for path in ("/.dockerenv", "/run/.containerenv"))


# The environment variable the token may arrive in, named once because four
# things have to agree about it: the flag's help, the fallback in `cli.main`,
# and the two files `scripts/install.sh` writes, which put it in front of the
# program by way of systemd's `EnvironmentFile` and compose's `env_file`.
#
# It exists because those two already load it and nettail could not read it.
# Both generated files used to fetch it back onto the command line as
# `${NETTAIL_WEB_TOKEN}`, which under systemd put the token into the argv and
# so into `ps`, the one thing keeping it in a file was meant to prevent, and
# under compose did not work at all: `${...}` there is interpolated on the
# host, from the host's own environment, which never had it. The container was
# started with an empty token and refused to run.
WEB_TOKEN_ENV = "NETTAIL_WEB_TOKEN"


def web_token_arg(text):
    """A token given on the command line, checked for the two ways it fails.

    Both failures are silent, which is why this exists rather than a note in
    the help. A token containing a slash is taken apart by the routing, so the
    URL the collector prints answers 404 for ever. A token with a byte over 127
    makes `compare_digest` raise on every request instead of returning False,
    and the server answers nothing at all. Either way the flag quietly does the
    opposite of what it is for, which is keeping one bookmark working.
    """
    token = text.strip()
    if not token:
        raise argparse.ArgumentTypeError("a web token cannot be empty")
    if not token.isascii():
        raise argparse.ArgumentTypeError(
            "a web token must be ascii; it is compared byte for byte and a "
            "wider character stops the comparison working at all")
    bad = [ch for ch in "/?#% 	" if ch in token]
    if bad:
        raise argparse.ArgumentTypeError(
            "a web token cannot contain %s; it is one path segment of a URL"
            % ", ".join(repr(ch) for ch in bad))
    return token


def web_host_arg(text):
    """A name given with `--web-host`, checked for what would make it useless.

    The name is matched against the `Host` header after that has been
    lowercased and stripped of its brackets and its port, so it is stored the
    same way. A port is the one thing people will reach to include, since the
    URL they are copying has one, and a name stored with a port would never
    match anything: the port is `--web-port` and is checked on its own. That
    is a silent failure of the same kind `web_token_arg` exists to catch, so
    it is refused here with the reason.

    Non-ascii is refused for the reason the token refuses it. The name becomes
    an `Origin` candidate handed to `compare_digest`, which raises on a
    non-ascii `str` rather than returning False, and every key press would
    then fail with nothing said.

    A pattern is refused because the flag is an allow-list and must stay one.
    Somebody reaching for `*` wants any name, and a routable bind gives them
    that without the flag; under loopback it is the thing the check exists
    to refuse. Stored as a literal it would match nothing and say nothing.
    """
    name = text.strip().lower()
    if not name:
        raise argparse.ArgumentTypeError("a web host cannot be empty")
    if "*" in name:
        raise argparse.ArgumentTypeError(
            "a web host is one name, not a pattern; a --web-bind other than "
            "loopback already answers to any name, and this flag adds a name "
            "under loopback or narrows a routable bind to the names given")
    if not name.isascii():
        raise argparse.ArgumentTypeError(
            "a web host must be ascii; it is compared byte for byte and a "
            "wider character stops the comparison working at all")
    if name.startswith("[") and name.endswith("]"):
        name = name[1:-1]
    if ":" in name:
        try:
            ipaddress.IPv6Address(name)
        except ValueError:
            raise argparse.ArgumentTypeError(
                "a web host is a name or an address without a port; the port "
                "is --web-port and is checked on its own") from None
    bad = [ch for ch in "/?#%@ \t" if ch in name]
    if bad:
        raise argparse.ArgumentTypeError(
            "a web host cannot contain %s; it is the host part of a URL"
            % ", ".join(repr(ch) for ch in bad))
    return name


def web_url_arg(text):
    """The address given with `--web-url`, reduced to an origin.

    It is the address a browser opens when something stands in front of this
    server, a reverse proxy most often, and it is written back out the way a
    browser writes an `Origin`: scheme and host lowercased, brackets round an
    IPv6 literal, and the port left out when it is the scheme's default. That
    is the form the `Origin` check compares against byte for byte, so a URL
    stored any other way would refuse every key press with nothing said.

    A path is refused rather than honoured. The routes start at the root, a
    proxy that serves the view under a prefix may or may not strip it before
    passing the request on, and guessing which would be a route that works
    behind one proxy and answers 404 behind the next. A trailing dot on the
    host is refused for a similar reason: nginx drops it from the `Host` it
    forwards, so the name stored with it would never be matched. A name with characters
    beyond ascii is refused before it gets that far and has to be given in its
    punycode form, which is what a browser sends anyway. A pattern is refused
    here too, in words about a URL rather than about `--web-host`, since what
    this flag does is more than add a name. The host part then goes through
    `web_host_arg`, so the rest are refused for the reasons given there.

    Two things a browser does to a host are done here too, or refused where
    doing them would be a guess. A backslash, a control character and the few
    other characters a browser will not keep in a host are refused, since the
    browser would open some other address than the one stored. And an address
    literal is written the way a browser serialises it: an IPv6 one compressed
    and lowercased, and a numeric host taken as IPv4 only when it is already
    four plain decimal parts, because a browser reads `127.000.0.1` or
    `0x7f.1` as an address and a stored spelling of it would match nothing.
    An IPv4 address mapped into IPv6 is refused rather than spelt, since not
    every interpreter this runs on spells it the way a browser does.
    """
    raw = text.strip()
    if not raw:
        raise argparse.ArgumentTypeError("a web url cannot be empty")
    if not raw.isascii():
        raise argparse.ArgumentTypeError(
            "a web url must be ascii, with any other name in its punycode "
            "form; it is compared byte for byte with what a browser sends")
    bad = [ch for ch in raw if ch in "\\<>^|" or ch < " " or ch == "\x7f"]
    if bad:
        raise argparse.ArgumentTypeError(
            "a web url cannot hold %s; a browser would not keep it in the "
            "address it opens" % ", ".join(sorted(set(map(repr, bad)))))
    try:
        parts = urlsplit(raw)
    except ValueError:
        # Unbalanced brackets, or brackets round something that is not an
        # IPv6 address, which urlsplit refuses itself on newer interpreters.
        raise argparse.ArgumentTypeError(
            "a web url's brackets hold an IPv6 address and nothing else, "
            "as in https://[fd00::1]") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise argparse.ArgumentTypeError(
            "a web url starts with https:// or http://, as the address a "
            "browser opens does")
    if "@" in parts.netloc:
        raise argparse.ArgumentTypeError(
            "a web url cannot carry a user name or a password")
    if parts.path not in ("", "/"):
        raise argparse.ArgumentTypeError(
            "a web url names a site and no path; the view is served from the "
            "root, so a proxy in front of it has to serve it from the root of "
            "a name of its own")
    if parts.query or parts.fragment or raw.endswith(("?", "#")):
        raise argparse.ArgumentTypeError(
            "a web url cannot carry a query or a fragment")
    try:
        port = parts.port
    except ValueError:
        raise argparse.ArgumentTypeError(
            "a web url's port has to be a number from 1 to 65535") from None
    if port == 0:
        raise argparse.ArgumentTypeError(
            "a web url's port has to be a number from 1 to 65535")
    if not parts.hostname:
        raise argparse.ArgumentTypeError("a web url has to name a host")
    if "[" in parts.netloc and ":" not in parts.hostname:
        # An IPvFuture literal, or a name someone bracketed. Older urlsplit
        # lets it through and drops the brackets, which would store a name
        # nobody typed.
        raise argparse.ArgumentTypeError(
            "a web url's brackets hold an IPv6 address and nothing else, "
            "as in https://[fd00::1]")
    if parts.hostname.endswith("."):
        raise argparse.ArgumentTypeError(
            "a web url's host cannot end in a dot; a proxy passes the name on "
            "without it, so the view would never recognise the address, and "
            "the name without the dot is the one to give")
    if "*" in parts.hostname:
        raise argparse.ArgumentTypeError(
            "a web url names one site, not a pattern; it is the single "
            "address a browser opens through the proxy")
    name = canonical_host(web_host_arg(parts.hostname))
    if port is None or port == DEFAULT_PORTS[scheme]:
        return "%s://%s" % (scheme, in_url(name))
    return "%s://%s:%d" % (scheme, in_url(name), port)


def canonical_host(name):
    """A host from `web_host_arg` as a browser writes it, or refused.

    A name is returned as it is. An IPv6 literal is compressed, which is the
    one spelling a browser sends. A host whose last label is a number is one
    a browser reads as IPv4, in decimal, octal or hex, so it is taken only
    when it is already the plain dotted form, which is the form a browser
    writes back out; any other spelling of an address is refused with the
    one that would work, since storing it would match nothing.
    """
    if ":" in name:
        address = ipaddress.IPv6Address(name)
        if address.ipv4_mapped is not None:
            raise argparse.ArgumentTypeError(
                "a web url's host is an IPv4 address mapped into IPv6; give "
                "the IPv4 address itself, %s" % address.ipv4_mapped)
        return str(address)
    last = name.split(".")[-1]
    numeric = last.isdigit() or (
        last[:2] == "0x" and all(ch in "0123456789abcdef" for ch in last[2:]))
    if not numeric:
        return name
    try:
        plain = str(ipaddress.IPv4Address(name))
    except ValueError:
        plain = None
    if plain != name:
        raise argparse.ArgumentTypeError(
            "a web url's host ends in a number, so a browser reads it as an "
            "IPv4 address; write it as four plain decimal parts, as a "
            "browser would, such as 192.0.2.10")
    return name


# The port a browser leaves out of a URL, and so out of the `Host` and the
# `Origin` it sends, for each scheme `--web-url` takes.
DEFAULT_PORTS = {"http": 80, "https": 443}


def url_endpoint(origin):
    """The name and port an origin from `web_url_arg` reaches.

    The name is in the form `host_allowed` reduces a header to, without
    brackets, and the port is the one meant whether it was written or not.
    """
    parts = urlsplit(origin)
    return parts.hostname, parts.port or DEFAULT_PORTS[parts.scheme]


def public_host(header, public):
    """Whether a `Host` header names the address `--web-url` gave.

    Kept apart from `split_host`, whose rule about a missing port is exactly
    right for a browser talking to this server directly and exactly wrong for
    one talking to a proxy: the browser leaves the port out because it is the
    proxy's default, and the proxy passes the name on as it found it. So the
    name is taken here bare, which is what the browser sent and what nginx's
    `$host` forwards, or with the port the browser would have named, which is
    what a proxy passing the header through untouched sends when that port is
    not the default. No other form of it is, and no other name.

    That is not a gap in the DNS rebinding guard. Rebinding needs a name the
    attacker controls, and this one was typed by the operator, which is the
    argument `--web-host` already rests on.
    """
    if not header or public is None:
        return False
    name, port = public
    shown = in_url(name)
    return header.strip().lower() in (shown, "%s:%d" % (shown, port))


def detail_refresh_arg(text):
    """Seconds between the details dialog re-asking, or 0 for never.

    Its own type rather than a bare `type=float`, which validates nothing: a
    negative interval, a NaN and an infinity all parse and all reach the page
    as a `setInterval` argument, where the first two mean "every frame" and
    the third means the timer never fires while still claiming to.
    """
    try:
        value = float(text)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(
            "%r is not a number of seconds" % (text,)) from None
    if value != value or value in (float("inf"), float("-inf")):
        raise argparse.ArgumentTypeError("a refresh interval has to be a "
                                         "real number of seconds")
    if value < 0:
        raise argparse.ArgumentTypeError("a refresh interval cannot be "
                                         "negative; 0 turns it off")
    return value


# The largest whole number this accepts on the detail route. A serial and an
# ask are both counters a page produced, so anything past what JavaScript can
# hold exactly is not one of them; and both are echoed back into every
# watching browser's frame, so an unbounded integer is a way to make the
# collector publish a very large number to everybody.
MAX_ASK = 2 ** 53


def _whole(value):
    """Whether this is a whole number in range, and not a bool wearing one.

    `isinstance(True, int)` is True in Python, so a body carrying `true` where
    a serial belongs would otherwise pass the type check and index the ring at
    1. Checked rather than coerced, because a caller sending a bool has not
    said what it meant.
    """
    return (isinstance(value, int) and not isinstance(value, bool)
            and 0 <= value <= MAX_ASK)


# One search as the request thread validated it: the query the walk runs, the
# position to carry on after, what the receive thread needs to count on, which
# is how many rows were shown before and the day of the last of them, and the
# timeframe to write back into the boxes: the From it resolved to, and the To
# only when one was typed.
SearchAsk = namedtuple("SearchAsk", "query after shown day from_text to_text")

SEARCH_FIELDS = frozenset(("src", "dst", "port", "from", "to", "last", "order",
                           "cursor"))
CURSOR_FIELDS = frozenset(("at", "shown", "day", "lo", "hi"))

# A day as the receive thread writes one into a cursor. Matched before
# `date.fromisoformat` is asked, which also takes `20261217` and week dates,
# and in ascii digits, which `\d` alone does not mean.
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _when(value):
    """Whether this is a time a cursor may carry.

    Either kind of number, since a browser writes `1000.0` back as `1000`,
    but never a bool. Compared and nothing else: the comparison is false for
    a NaN, for either infinity and for an integer too large for a float,
    where `math.isfinite` or `float` would raise on the last.
    """
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and 0 <= value <= CURSOR_TIME_MAX)


def _ingest_id(value):
    """Whether this is a count or an ingest id: whole, and one SQLite holds."""
    return (isinstance(value, int) and not isinstance(value, bool)
            and 0 <= value <= INGEST_ID_MAX)


def _address(value):
    """An address as the store spells it, or None when none was given.

    None is a field left out or sent as null. An empty string is not an
    address and is refused like any other text that is not one.

    Stripped, because an address pasted from somewhere else arrives with
    spaces round it, and written back out through `ipaddress`, which gives
    the spelling netflume decodes into, so that `2001:DB8::0001` finds what
    was stored as `2001:db8::1`. A string is insisted on first, since
    `ip_address` takes a number as well and would read 5 as `0.0.0.5`.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(NOT_AN_ADDRESS)
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        raise ValueError(NOT_AN_ADDRESS) from None


def _cursor(cursor):
    """The position, count, day and bounds a cursor carries, or ValueError.

    The cursor is the collector's own and the page hands it back unread, so
    anything not in the shape the receive thread writes is refused whole.
    Every number is held to its range before anything uses it, because each
    of them, unbounded, raises somewhere further on rather than being
    refused: in `datetime` on Windows for a time, at the SQLite bind for an
    ingest id. An exception that escapes a handler is swallowed and the
    browser sees a dropped connection with no sentence.
    """
    if not isinstance(cursor, dict) or set(cursor) != CURSOR_FIELDS:
        raise ValueError(NOT_OUR_CURSOR)
    at, shown, day = cursor["at"], cursor["shown"], cursor["day"]
    lo, hi = cursor["lo"], cursor["hi"]
    if not (isinstance(at, list) and len(at) == 2 and _when(at[0])
            and _ingest_id(at[1])):
        raise ValueError(NOT_OUR_CURSOR)
    if not (_ingest_id(shown) and _when(lo) and _when(hi) and lo <= hi):
        raise ValueError(NOT_OUR_CURSOR)
    if day is not None:
        if not isinstance(day, str) or not _DAY.fullmatch(day):
            raise ValueError(NOT_OUR_CURSOR)
        try:
            datetime.date.fromisoformat(day)
        except ValueError:
            raise ValueError(NOT_OUR_CURSOR) from None
    return (search.Position(float(at[0]), at[1]), shown, day, float(lo),
            float(hi))


def search_request(payload, now):
    """A posted search as a `SearchAsk`, or ValueError with a sentence to show.

    Every field is optional, and null is the same as absent. Without a cursor
    the timeframe is resolved here, against `now`, and the bounds it resolved
    to go into the answer's cursor through the receive thread. With one the
    bounds are the cursor's and a From, a To or a span beside it is refused:
    a continue runs over the bounds its first page resolved, so that a "last
    hour" does not slide between pages. The To written back for the boxes is
    None unless this request typed one, whatever bound the search ran to.
    """
    if not isinstance(payload, dict) or set(payload) - SEARCH_FIELDS:
        raise ValueError(NOT_A_SEARCH)
    src = _address(payload.get("src"))
    dst = _address(payload.get("dst"))
    port = payload.get("port")
    # Tested with `is not None` and `_whole`, which refuses a bool: port 0 is
    # a port, and `true` is not one.
    if port is not None and not (_whole(port) and port <= 65535):
        raise ValueError(NOT_A_PORT)
    order = payload.get("order")
    if order is None:
        order = "newest"
    if order not in ("newest", "oldest"):
        raise ValueError(NOT_AN_ORDER)
    frm, to, last = payload.get("from"), payload.get("to"), payload.get("last")
    cursor = payload.get("cursor")
    if cursor is not None:
        if frm is not None or to is not None or last is not None:
            raise ValueError(NOT_OUR_CURSOR)
        after, shown, day, lo, hi = _cursor(cursor)
    else:
        # A span longer than the clock has run reaches back before 1970,
        # where the boxes cannot write a time, and one too large for a float
        # raises before it reaches anything. Both ask for every stored flow,
        # so both are cut to a span that starts before the first one could
        # have arrived, and the lower bound becomes the beginning.
        if (isinstance(last, int) and not isinstance(last, bool)
                and last > now):
            last = int(now) + 1
        lo, hi = search.timeframe(frm, to, last, now)
        lo = max(lo, 0.0)
        after, shown, day = None, 0, None
    try:
        from_text = None if lo == 0.0 else search.box_text(lo)
        # Only a To that was typed goes back into its box. An empty To is
        # now, so leaving it empty is the truth, and the page opens on a
        # preset: a To written back from that answer filled the box from
        # the first second, and every later search from the boxes stopped
        # at the minute the page opened. A continue posts no To, so it
        # writes none back either.
        to_text = None if to is None else search.box_text(hi)
    except (OverflowError, OSError, ValueError):
        # Every bound has been held to a range the platform converts by now,
        # so this is the backstop for one that slipped by, which is answered
        # in words rather than with a connection dropped.
        raise ValueError(NOT_OUR_CURSOR if cursor is not None
                         else NOT_A_TIME) from None
    query = search.Query(src, dst, port, lo, hi, order == "newest")
    return SearchAsk(query, after, shown, day, from_text, to_text)


class SearchJob:
    """One search's records on their way to the receive thread to be drawn.

    `reply` is where the drawn answer comes back, with room for exactly one.
    `abandoned` is set by a request thread that stopped waiting, so that a
    loop arriving late skips the job rather than drawing rows nobody reads.
    """

    def __init__(self, ask, result):
        self.ask = ask
        self.result = result
        self.reply = queue.Queue(maxsize=1)
        self.abandoned = threading.Event()


def new_token():
    """A fresh path token. Urlsafe, because it goes in a URL."""
    return secrets.token_urlsafe(24)


def _frame(event, payload):
    """One server-sent event, ready to go on the wire."""
    return "event: %s\ndata: %s\n\n" % (event, json.dumps(payload, default=str))


class _Handler(BaseHTTPRequestHandler):
    """Ten routes and nothing else.

    The page, the stream, the flags font, one key press, one question about a
    flow, one tab's filter, one ask for older stored flows, the search page,
    one search of the stored flows, and a ping that says whether this collector
    would take a stream. Matched exactly rather than by prefix, so a path this
    does not name is a 404 and never a file on disk.
    """

    # Named so that a response says as little about what is running as it can.
    server_version = "nettail"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    # socketserver puts this on the socket in setup(), so it governs reading
    # the request line, the headers and the body. The stream lifts it again
    # once it starts writing, for the reason given there.
    timeout = REQUEST_TIMEOUT

    def log_message(self, fmt, *args):
        """Say nothing.

        The default writes a line to stderr per request. On a terminal running
        the sticky header or the status bar that line lands inside a scroll
        region those two are managing, and corrupts what is drawn there. There
        is no quieter setting that is safe, because the problem is the writing
        rather than the volume, so this says nothing at all. What a browser did
        is the browser's business anyway.
        """

    def log_error(self, fmt, *args):
        """Also nothing, for the same reason."""

    # -- the checks ---------------------------------------------------------

    @property
    def site(self):
        return self.server.site

    def _local_addr(self):
        """The address this connection arrived on, wildcard bind included.

        The fallback is `bound_addr` and not `bind`, which since binding and
        serving became two steps is the name of a method. Reading it gave back
        a bound method, which matches no Host header ever sent, so the branch
        that exists to fall back gracefully refused the request instead.
        """
        try:
            return self.connection.getsockname()[0]
        except OSError:
            return self.site.bound_addr

    def _refuse(self, code, why):
        # The connection goes with the refusal. Several of the callers below
        # answer a POST before its body has been read, and on a kept-alive
        # connection those unread bytes would be parsed as the next request
        # line, so the browser's following key press would be answered with
        # nonsense. Closing is cheaper than draining a body already ignored.
        self.close_connection = True
        body = (why + "\n").encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        # Said out loud as well as done. Closing without announcing it is legal
        # and leaves the client to discover it, which for a browser reusing the
        # connection means one request failing for no visible reason.
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _route(self):
        """The part of the path after the token, or None when it does not match.

        The token is compared with `compare_digest` rather than `==` so that a
        wrong guess takes the same time as any other wrong guess. It is a long
        random string and the difference is not the weak point here, but the
        habit costs nothing and the alternative is explaining why it was fine.
        """
        parts = self.path.split("?", 1)[0].split("/")
        # "", "t", token, rest...
        if len(parts) < 3 or parts[1] != "t":
            return None
        # `compare_digest` refuses a str with a byte over 127 in it by raising
        # rather than by returning False, and http.server hands this method the
        # request line decoded as latin-1, so any byte at all can arrive here.
        # A token is urlsafe base64 and can never contain one, so this is only
        # ever true of a request that was never going to match. Checked rather
        # than caught, because the alternative is an unauthenticated request
        # producing a traceback, and a traceback goes to stderr, which is the
        # one place a thread other than the receive loop must never write.
        if not parts[2].isascii():
            return None
        if not hmac.compare_digest(parts[2], self.site.token):
            return None
        return "/".join(parts[3:])

    def _checked(self):
        """Common checks. Returns the route, or None having already answered."""
        header = self.headers.get("Host")
        if not (public_host(header, self.site.public_endpoint)
                or host_allowed(header, self._local_addr(), self.site.port,
                                self.site.hosts, self.site.restricted)):
            # Deliberately the same answer a bad token gets. A response that
            # distinguished them would tell somebody probing which of the two
            # they had got right.
            #
            # The reader at the terminal is owed more than the browser is,
            # though, and gets it out of band. A publish that maps this port
            # to a different one on the host is the ordinary way to arrive
            # here: the browser names the host's port, this knows only its
            # own, and the 404 that follows is indistinguishable from a bad
            # token. Noting the port is the whole of what happens on this
            # thread. The receive loop reports it, because a line written
            # from here lands inside the scroll region and takes the header
            # and the status bar with it.
            asked = port_named(self.headers.get("Host"))
            if asked is not None and asked != self.site.port:
                self.site.port_notice = asked
            self._refuse(404, "not found")
            return None
        route = self._route()
        if route is None:
            self._refuse(404, "not found")
            return None
        return route

    # -- GET ----------------------------------------------------------------

    def do_GET(self):
        route = self._checked()
        if route is None:
            return
        if route == "":
            self._page(self.site.page, self.site.policy)
        elif route == "events":
            self._stream()
        elif route == "ping":
            self._ping()
        elif route == FONT_FILE:
            self._font()
        elif route == "search":
            # In the words the search route uses, since a page that could
            # search nothing would be a page of refusals.
            if not self.site.search_enabled:
                self._refuse(404, "this collector keeps no flow history")
                return
            self._page(self.site.search_page, self.site.search_policy)
        else:
            self._refuse(404, "not found")

    def _page(self, page, policy):
        """A page with its own policy, and the same headers whichever it is."""
        body = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", policy)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _font(self):
        """The flags font, or a 404 saying the wheel was built without it.

        Behind the token like everything else here. It is only a font, but an
        unguarded route would answer a scanner that never had the token and
        say what this is, and the interface has exactly one door on purpose.
        """
        if self.site.font is None:
            self._refuse(404, "no flags font in this build")
            return
        self.send_response(200)
        self.send_header("Content-Type", "font/woff2")
        self.send_header("Content-Length", str(len(self.site.font)))
        self.send_header("Cache-Control", FONT_CACHE)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(self.site.font)

    def _ping(self):
        """No content when this collector would take a stream, 503 while closing.

        What a page asks when its stream was refused, since `EventSource`
        is told the status of a refusal and never says what it was. Three
        answers mean three different things to a tab left open across a
        restart. Nothing at all is a collector that is not up yet, and so is
        this 503, which is one on its way down: both are worth waiting out.
        A 404 is the gate in front of every route here, which is what a tab
        holding a token from before the restart meets when the collector came
        back with another: no amount of waiting fixes that. And this answering
        204 while the stream was refused leaves the watcher cap, which is a
        refusal of a different kind and is told as one.
        """
        code = 503 if self.site.bus.closing else 204
        self.close_connection = True
        self.send_response(code)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def _stream(self):
        site = self.site
        # A tab that gave its stream up in the background comes back with its
        # filter in the query, so that it is filtering from the first flow of
        # the new subscription rather than from whenever a second request
        # caught up with it. Refused rather than trimmed when it is not a
        # term, since the page never sends one that is not.
        query = parse_qs(urlsplit(self.path).query)
        term = query.get("filter", [""])[-1]
        if len(term) > FILTER_MAX:
            self._refuse(400, "a filter term is at most %d characters" % FILTER_MAX)
            return
        # And the newest stored row it already holds, so that the replay can
        # start after it. Refused when it is not a row number, for the reason
        # the term is: the page never sends one that is not, and a bad one
        # dropped later would end the stream with a 200 already sent, which a
        # browser retries for ever.
        after = query.get("after", [""])[-1]
        if after and not (after.isascii() and after.isdigit()
                          and len(after) <= 16 and _whole(int(after))):
            self._refuse(400, "after is the number of a stored row")
            return
        # A replay is owed only where there is a loop to build it. Without one
        # the tab goes straight onto the live stream, since a client blocked
        # for a release that nothing would ever send is a stream that greets
        # and then says nothing at all.
        replaying = bool(after) and site.store_enabled
        subscriber = site.bus.subscribe_blocked if replaying else site.bus.subscribe
        client = subscriber(limit=MAX_CLIENTS, term=term)
        if client is None:
            # Either the cap is reached or the collector is going away. Both are
            # temporary from the browser's point of view, so both say so.
            self._refuse(503, "too many watchers, or the collector is closing")
            return

        # Everything from here is inside the finally that gives the place back,
        # the header write included. wfile is unbuffered, so end_headers goes
        # straight at the socket and raises if the peer has already gone. With
        # the subscription taken outside this, that raise would leak a client
        # the feed goes on publishing to and which nothing ever drains, and
        # four of those leave the cap full of connections that do not exist.
        site.watching.add(threading.current_thread())
        try:
            # The request timeout was there to stop a connection stalling
            # before it said what it wanted. This one has said, and what it
            # asked for is to be sent things for as long as its tab is open,
            # which on a quiet network means minutes of saying nothing. Leaving
            # the timeout on would make a slow reader look like a stalled
            # request and cut the stream. Falling behind is already answered by
            # the bounded queue, and going away by the peer check below.
            self.connection.settimeout(None)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            if replaying:
                # Asked for rather than built here. The store's connection
                # belongs to the receive thread, which is also the only thread
                # that can promise the replay stops exactly where the live
                # flows start: it writes every row and skips this client
                # while it is blocked, so nothing lands between its read and
                # its release. Reading the store from here was the defect
                # that ended every returning tab's stream after the greeting.
                # A full queue means no replay rather than no stream, and
                # the tab is told so on its own queue, ahead of the live
                # flows: the greeting still says a replay is on offer, so
                # without the line the page would suppress its own note
                # about the gap and the rows would go missing silently.
                try:
                    site.lookups.put_nowait(
                        ("after", client, int(after), term, None))
                except queue.Full:
                    site.bus.note(client, "The flows this tab missed while it "
                                  "was away were not replayed: the collector "
                                  "had too many lookups waiting. Switch away "
                                  "and back to ask again.")
                    site.bus.release(client)
            # No content length, so the body runs until the connection closes,
            # which is what a stream is.
            self.close_connection = True
            self._pump(client)
        except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
            # The tab was closed, or the far end went away. Neither is news.
            pass
        finally:
            site.watching.discard(threading.current_thread())
            site.bus.unsubscribe(client)

    def _pump(self, client):
        """Move events from one client's queue onto its socket until it ends."""
        bus = self.site.bus
        # The greeting is everybody's but for two things that are this
        # subscription's own: the id the page changes its filter by, and the
        # filter it is under, which a tab coming back from the background
        # compares with the one it asked for.
        greeting = bus.hello()
        greeting["client"] = client.id
        greeting["filter"] = client.term
        greeting["filter_max"] = FILTER_MAX
        greeting["restore_max"] = RESTORE_MAX if self.site.store_enabled else 0
        greeting["history_rows"] = HISTORY_ROWS if self.site.store_enabled else 0
        greeting["search"] = bool(self.site.search_enabled)
        self._send(_frame("hello", greeting))
        idle_since = time.time()
        while True:
            events, dropped = bus.drain(client)
            if dropped:
                # Said out loud rather than papered over. A stream with a hole
                # in it that looks continuous is worse than one that admits it.
                self._send(_frame("dropped", {"count": dropped}))
            for kind, data in events:
                self._send(_frame(kind, data))
            if events or dropped:
                idle_since = time.time()
                continue
            # Emptied before the closed flag is looked at, so that the exit
            # summary published a moment before shutdown is still sent.
            if client.closed:
                return
            client.ready.wait(POLL)
            client.ready.clear()
            # A browser that has gone away says so by closing its end, and the
            # only way this thread finds out is by looking. Waiting for the
            # next heartbeat write to fail would work, but it would also hold
            # this watcher's place against the cap for as long as the heartbeat
            # interval, so somebody who closed four tabs and opened one would
            # be turned away by four connections that no longer exist.
            if self._peer_gone():
                return
            if time.time() - idle_since >= HEARTBEAT:
                # A comment frame. The browser ignores it; everything between
                # here and the browser learns the connection is alive.
                self._send(": ping\n\n")
                idle_since = time.time()

    def _peer_gone(self):
        """Whether the browser has closed its end.

        A client of a stream sends nothing, so anything readable on the
        socket is either the end of it or a request this handler is never
        going to answer. Peeked rather than read, so that nothing is taken
        off a socket this thread does not otherwise consume.
        """
        try:
            readable, _w, _x = select.select([self.connection], [], [], 0)
            if not readable:
                return False
            return self.connection.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def _send(self, text):
        self.wfile.write(text.encode("utf-8"))
        self.wfile.flush()

    # -- POST ---------------------------------------------------------------

    def do_POST(self):
        # The body comes off the socket before anything is decided, including
        # whether the token was any good.
        #
        # This is not politeness. Answering and closing while the client is
        # still writing hands it a reset instead of the answer, and the answer
        # is the useful part: a browser posting to a read-only collector saw a
        # broken connection rather than the 403 that explains itself, and one
        # posting with a stale token, which is what a bookmark holds after a
        # restart, saw the same instead of a 404. The cost is a bounded read
        # from a client that has already been allowed to send headers.
        try:
            # A Content-Length that is not a number is exactly as malformed as
            # a body that is not json, and int() raising is a traceback rather
            # than an answer, so it is caught rather than left to escape.
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._refuse(400, "expected a small json body")
            return
        if length <= 0 or length > BODY_MAX:
            # Not read. A length this program will not accept is not a length
            # it should spend time swallowing either, and one it cannot trust
            # is not a length it can use to get back in step, which is why
            # every refusal takes the connection with it.
            self._refuse(400, "expected a small json body")
            return
        raw = self.rfile.read(length)

        route = self._checked()
        if route is None:
            return
        if route not in ("key", "detail", "filter", "history", "search"):
            self._refuse(404, "not found")
            return

        # A cross-origin form or fetch names where it came from. The token in
        # the path already means an attacker has nothing to aim with, but a
        # request that says it came from somewhere else is refused on its own
        # account rather than on the strength of the token alone. Shared by
        # every route, because the reasoning has nothing to do with what the
        # request goes on to ask for.
        origin = self.headers.get("Origin")
        if origin and not self._origin_ok(origin, route):
            self._refuse(403, "bad origin")
            return

        if route == "detail":
            self._detail(raw)
        elif route == "filter":
            self._filter(raw)
        elif route == "history":
            self._history(raw)
        elif route == "search":
            self._search(raw)
        else:
            self._key(raw)

    def _key(self, raw):
        """One key press, on its way to the dispatch the terminal also uses."""
        # The readonly refusal lives here rather than beside the origin check,
        # because it is about changing what the collector is doing and the
        # other routes change nothing. Asking what a flow was is reading, and
        # a view served for watching is still a view somebody may want to
        # read properly.
        if self.site.readonly:
            self._refuse(403, "this collector is serving the display only")
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
            key = payload["key"]
            value = payload.get("value")
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            self._refuse(400, "expected {\"key\": \"...\"}")
            return

        if not isinstance(key, str) or key not in self.site.allowed:
            # Only keys the collector already answers, so this route is a
            # keyboard rather than a way to reach anything else.
            self._refuse(400, "not a key this collector takes")
            return
        if value is not None and (not isinstance(value, str)
                                  or len(value) > 64):
            self._refuse(400, "a key's value must be a short string")
            return

        try:
            self.site.keys.put_nowait((key, value))
        except queue.Full:
            self._refuse(503, "the collector is not keeping up with the keys")
            return
        self._queued()

    def _detail(self, raw):
        """One question about a flow, on its way to the receive thread.

        Every field is checked here rather than where the report is built,
        because this is the boundary: what arrives is text off the wire, and
        the report puts what it is handed in front of every browser watching.
        An address is parsed and written back out through `ipaddress`, which
        gives the spelling netflume decodes into, so that what comes back from
        a browser matches a key in the tally rather than merely looking like
        one.
        """
        try:
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise TypeError
            ask = payload["ask"]
            serial = payload.get("n")
            ends = payload.get("ends")
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            self._refuse(400, "expected an ask, a serial and two ends")
            return
        # And nothing else, so a body carrying a field this does not know
        # about is refused rather than half read. There is one page asking and
        # this program serves it.
        if set(payload) - {"ask", "n", "ends"}:
            self._refuse(400, "that is not a question this collector takes")
            return
        if not _whole(ask) or (serial is not None and not _whole(serial)):
            self._refuse(400, "an ask and a serial are whole numbers")
            return
        if ends is None:
            ends = [None, None]
        if not isinstance(ends, list) or len(ends) != 2:
            self._refuse(400, "ends are two addresses, either of which may "
                              "be null")
            return
        checked = []
        for end in ends:
            if end is None:
                checked.append(None)
                continue
            if not isinstance(end, str) or len(end) > 64:
                self._refuse(400, "an end is an address or null")
                return
            try:
                checked.append(str(ipaddress.ip_address(end)))
            except ValueError:
                self._refuse(400, "an end is an address or null")
                return

        try:
            self.site.asks.put_nowait((ask, serial, tuple(checked)))
        except queue.Full:
            self._refuse(503, "the collector is not keeping up with the "
                              "questions")
            return
        self._queued()

    def _filter(self, raw):
        """One tab's filter, set on its own subscription.

        Allowed under --web-readonly for the reason the detail route is: it
        changes what one browser is sent and nothing about what the collector
        is doing. Set straight on the feed rather than queued for the receive
        loop, because the feed's lock is what every publish takes and so is
        already the thing that makes the change land between two flows, and
        a queue would only make it land later.

        The term is never put in front of anybody but the tab that set it,
        which receives it back inside its own `filter` event, so it needs no
        more checking than being a string of reasonable length. The client id
        is only ever compared for equality, never with `compare_digest`, so it
        can be any string at all and an unknown one simply finds nothing.
        """
        try:
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise TypeError
            client = payload["client"]
            term = payload["term"]
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            self._refuse(400, "expected a client and a term")
            return
        if set(payload) - {"client", "term"}:
            self._refuse(400, "that is not a filter this collector takes")
            return
        if not isinstance(client, str) or not isinstance(term, str):
            self._refuse(400, "a client and a term are strings")
            return
        if len(term) > FILTER_MAX:
            self._refuse(400, "a filter term is at most %d characters" % FILTER_MAX)
            return
        if not self.site.bus.set_filter(client, term):
            # A tab whose stream has just gone, in the background or to a
            # restart. It asks again with its term in the query when it
            # reconnects, so a refusal here loses nothing.
            self._refuse(404, "no such watcher")
            return
        self._queued()

    def _history(self, raw):
        """One tab's ask for stored flows older than the ones it holds.

        Allowed under --web-readonly for the reason the filter route is: it
        changes what one browser is sent and nothing the collector is doing.
        Queued for the receive loop rather than answered here, for the reason
        a replay is: the store is that thread's. The filter the answer obeys is
        the one the subscription is under when the ask is taken, which is the
        one the page is showing, so it travels on the queue entry rather than
        being read again when the loop gets there.

        The ask's own id rides with it and comes back on the answer, which is
        how the page tells its answer from one to an ask it has given up on.
        The cursor cannot do that: after a filter change the next ask usually
        names the same row, and an answer made under the old term would pass
        for the new one's.
        """
        try:
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise TypeError
            client_id = payload["client"]
            before = payload["before"]
            ask = payload["ask"]
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            self._refuse(400, "expected a client, a row to look before and "
                              "an ask")
            return
        if set(payload) - {"client", "before", "ask"}:
            self._refuse(400, "that is not a question this collector takes")
            return
        if not isinstance(client_id, str) or not _whole(before) or before < 1:
            self._refuse(400, "a client is a string and before is the number "
                              "of a stored row")
            return
        if not _whole(ask):
            self._refuse(400, "an ask is a whole number")
            return
        if not self.site.store_enabled:
            self._refuse(404, "this collector keeps no flow history")
            return
        client = self.site.bus.client(client_id)
        if client is None:
            self._refuse(404, "no such watcher")
            return
        try:
            self.site.lookups.put_nowait(
                ("before", client, before, client.term, ask))
        except queue.Full:
            self._refuse(503, "the collector is not keeping up with the "
                              "questions")
            return
        self._queued()

    def _search(self, raw):
        """One search of the stored flows, answered with what it found.

        The one route that answers with its result rather than with
        `{"queued":true}`. Every other answer arrives on the stream, and the
        search page has no stream: it has no table to keep live, and a fifth
        tab holding one open would be refused by the watcher cap for nothing.
        So this thread waits for its rows, which it may only do because the
        wait is bounded and only one search runs at a time.

        The walk runs here, on a read-only connection `search.run` opens for
        this search alone, which is the one amendment to what a request
        thread may do. What a row looks like is still decided on the receive
        thread: the records go there on `searches`, the loop draws them, and
        this thread writes out what comes back. Allowed under --web-readonly,
        since reading what was stored changes nothing the collector is doing.
        """
        site = self.site
        if not site.search_enabled:
            self._refuse(404, "this collector keeps no flow history")
            return
        # One clock reading for the whole answer, so that the timeframe a
        # "last hour" resolves to and the zone said beside it agree.
        now = time.time()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            # Answered as a body that is not a search, in the same json the
            # other refusals here are, so the page has its sentence and its
            # table head whatever it sent.
            payload = None
        try:
            ask = search_request(payload, now)
        except ValueError as exc:
            self._search_answer(400, {"error": str(exc)}, now)
            return
        # Taken without waiting, and outside the `try` below, so that a
        # search refused for being second never releases the first's slot.
        if not site.search_slot.acquire(blocking=False):
            self._search_answer(503, {"error": SEARCH_BUSY}, now)
            return
        # Held until the answer is written, and given back in a `finally`
        # that covers the writing too: a browser that has gone away makes
        # the write raise, and the slot must not go with it.
        try:
            self._search_held(ask, now)
        finally:
            site.search_slot.release()

    def _search_held(self, ask, now):
        """The part of a search that runs with the slot held."""
        site = self.site
        try:
            result = search.run(site.store_path, ask.query, after=ask.after,
                                limit=SEARCH_ROWS, budget=SEARCH_BUDGET)
        except (sqlite3.Error, ValueError, TypeError, RecursionError):
            # A store that is missing, locked or not a store at all, and a
            # stored record that will not parse, parses as something that is
            # not a record, or is nested deeper than json will follow, which
            # it refuses with a RecursionError rather than a ValueError. Each
            # is a failure to say, never an empty result, which would tell
            # the reader there was nothing to find, and never an exception
            # let out, which the browser sees as a dropped connection.
            self._search_answer(500, {"error": SEARCH_UNREADABLE}, now)
            return
        job = SearchJob(ask, result)
        try:
            site.searches.put_nowait(job)
        except queue.Full:
            # Only reached with a job given up on still waiting, and a
            # second will not fit beside the one running; to the reader that
            # is another search in the way.
            self._search_answer(503, {"error": SEARCH_BUSY}, now)
            return
        try:
            reply = job.reply.get(timeout=SEARCH_WAIT)
        except queue.Empty:
            job.abandoned.set()
            self._search_answer(503, {"error": SEARCH_LATE}, now)
            return
        if "error" in reply:
            # The receive loop could not draw what it was handed. That is a
            # stored record it could not make a row of, so it is the store
            # that could not be read, and said in the words that say so.
            self._search_answer(500, {"error": reply["error"]}, now)
            return
        answer = dict(reply)
        answer["from"] = ask.from_text
        answer["to"] = ask.to_text
        self._search_answer(200, answer, now)

    def _search_answer(self, code, answer, now):
        """Every answer past the door, refusals and results alike.

        Each one carries the columns and the zone, because the search page has
        no greeting to learn them from: a page that opened into a refusal
        still has a table head and words beside its timeframe. The door is
        answered by `_refuse` in plain text and carries neither: the 404 a
        wrong token or Host gets, the Origin's 403, the 400 for a body whose
        length is missing, unreadable or too large, and the 404 of a collector
        with the store off, which has no search to describe. The page shows
        those in the words they came in. A refusal closes the connection, as
        `_refuse` does, and a result is not kept, since the store it describes
        is changing.
        """
        answer = dict(answer)
        answer["columns"] = list(self.site.columns)
        answer["zone"] = search.zone_text(now)
        body = json.dumps(answer, default=str).encode("utf-8")
        refused = code != 200
        if refused:
            self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if refused:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _queued(self):
        """The one answer the control routes give: it was accepted.

        Never the report itself. What was asked for is read on the receive
        thread and published to the stream, so the useful answer arrives
        there and this only says the question was accepted. A filter is set
        by the time this is sent, and its answer comes back on the stream as
        well, as the `filter` event marking where it took effect.
        """
        body = b"{\"queued\":true}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _origin_ok(self, origin, route):
        # In the open case the origin is held to the name this request
        # carried; otherwise to the address and the names, as the Host was.
        host = None if self.site.restricted else self.headers.get("Host")
        local = self._local_addr()
        if origin_allowed(origin, local, self.site.port, self.site.hosts,
                          host, self.site.public):
            return True
        # Refused with the same two words whatever the reason, and the
        # browser is told nothing more. The reader at the terminal is told
        # the rest, out of band and by the receive loop, as a refused port
        # is: what was sent, and what would have been taken instead. Only
        # the start of each header is kept, since only the start is ever
        # printed and a header may be most of 64 KB.
        origin = origin[:WIRE_KEPT]
        if host is not None:
            host = host[:WIRE_KEPT]
        self.site.note_origin((
            origin, host,
            origin_candidates(local, self.site.port, self.site.hosts, host,
                              self.site.public),
            route))
        return False


class _Server(ThreadingHTTPServer):
    # A watcher's thread lives as long as its tab, so nothing may wait on one
    # at exit. The ordered shutdown below is the mechanism; this is the
    # backstop for a thread that has somehow got past it.
    daemon_threads = True
    allow_reuse_address = True

    def process_request(self, request, client_address):
        """Start a thread for one connection, and note it before it starts.

        `ThreadingMixIn` keeps no list of its threads when they are daemons,
        and `stop` needs one: a request being refused for its origin as the
        run ends notes the refusal after the receive loop's last turn, and
        only a join tells the final report it has everything. Noted here, on
        the serving thread and before `start`, so a thread cannot be running
        and unnoted at the moment `shutdown` returns.
        """
        thread = threading.Thread(target=self.process_request_thread,
                                  args=(request, client_address), daemon=True)
        self.site.track(thread)
        thread.start()

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.site.untrack(threading.current_thread())

    def handle_error(self, request, client_address):
        """Say nothing about a request that raised.

        The default prints a traceback to stderr, and this is the one thing in
        the program that must not: `sticky.py` and `statusbar.py` are managing
        a scroll region on that terminal, and several pages of traceback landing
        inside it corrupts the display until the next repaint, if there is one.
        Silencing `log_message` alone was not enough, because it only covers
        what the handler chooses to say, not what escapes it.

        A specific bug is better fixed than swallowed, and the two that were
        reachable from an unauthenticated request are fixed above rather than
        left to this. What this is for is the next one.
        """


class WebInterface:
    """The server, the token, and what a request is allowed to do.

    Held by `cli.main` for the life of a run. Everything a handler needs is
    reachable from here, which is how a handler manages to need nothing else.
    """

    def __init__(self, bus, keys, allowed, bind="127.0.0.1",
                 port=DEFAULT_WEB_PORT, token=None, readonly=False,
                 hosts=(), asks=None, lookups=None, public=None,
                 searches=None, store_path=None, columns=()):
        self.bus = bus
        self.keys = keys
        # Where a search's records wait for the receive loop to draw them,
        # and the store the search walks. Both or neither: the route answers
        # 404 without either, as the history route does without a store,
        # and a server stood up with neither, which is every caller that
        # does not search, is exactly what it was before. `columns` is what
        # every search answer carries in place of a greeting.
        self.searches = searches
        self.store_path = store_path
        self.search_enabled = searches is not None and store_path is not None
        self.columns = columns
        # One search at a time, from any browser. ThreadingHTTPServer starts
        # a thread per connection and caps nothing, and this is what stops
        # readers piling up on the file.
        self.search_slot = threading.Lock()
        # Where a browser's questions about a flow wait for the receive loop,
        # which is the only thread that may read what the collector has
        # counted. One is made here when a caller has none, so that a server
        # stood up on its own still answers the route rather than raising on
        # it; a real run hands over the queue its loop drains.
        self.asks = asks if asks is not None else queue.Queue(
            maxsize=ASK_QUEUE_MAX)
        # And where the two questions answered out of the flow store wait for
        # the same loop, for the same reason: the store is that thread's. A
        # tab back from the background asks for the flows it missed, as
        # ("after", client, ingest_id, term), and one scrolling up asks for
        # older ones, as ("before", client, ingest_id, term). Unlike the asks
        # there is no queue made here when a caller brings none, because
        # nothing would drain it: a stream that asks is put on the live feed
        # at once, a scroll up is refused, and the greeting says neither is
        # on offer.
        self.lookups = lookups
        self.store_enabled = lookups is not None
        self.allowed = frozenset(allowed)
        self.bind_addr = bind
        self.port = port
        # The names the view answers to besides its address, in the order they
        # were given, because the first one is the one the printed URL uses
        # when there is no `--web-url`.
        # Reduced to the form the Host header is reduced to, lowercased and
        # without brackets, here as well as by the flag, for a caller that is
        # not the flag: a bracketed literal left as given would match nothing
        # and be bracketed twice in the URL.
        #
        # The name from `--web-url` joins them, last. That is what makes the
        # Host check compare names under a routable bind once a proxy is
        # named, as a name from `--web-host` does: the view then answers to
        # its address, its names and the proxy's, rather than to anything at
        # all. It also lets the name reach this port directly, which is
        # `--web-host` behaviour and no wider than it.
        #
        # Put through the flag's own reduction for a caller that is not the
        # flag, since an origin stored any other way matches nothing.
        self.public = web_url_arg(public) if public else None
        self.public_endpoint = (url_endpoint(self.public) if self.public
                                else None)
        named = list(hosts)
        if self.public_endpoint:
            named.append(self.public_endpoint[0])
        self.hosts = tuple(dict.fromkeys(
            name.strip().strip("[]").lower() for name in named))
        # Whether names are compared at all, from the requested bind for now
        # and from the bound address once there is one; see bind().
        self.restricted = hosts_restricted(bind, self.hosts)
        # What was actually bound, once it has been. Starts as what was asked
        # for so that anything reading it before bind() gets something sensible
        # rather than None.
        self.bound_addr = bind
        self.token = token or new_token()
        self.readonly = readonly
        self.page = load_page()
        self.font = load_font()
        self.policy = content_policy(self.page)
        # Each page has a policy of its own, because each names the hashes of
        # its own inline blocks and a policy naming both would let either
        # page run the other's script.
        self.search_page = load_page(SEARCH_PAGE_FILE)
        self.search_policy = content_policy(self.search_page)
        self.watching = set()
        # Every thread answering a connection, streams included, so that
        # `stop` can wait for the requests still in flight when it is called.
        self.handlers = set()
        self._handlers_lock = threading.Lock()
        # A port some request named in its `Host` header that is not the one
        # this is listening on. Written by a request thread and read and
        # cleared by the receive loop, and that is the whole of the traffic on
        # it: one assignment of one integer, which cannot grow, cannot block,
        # and cannot be lost in a way that matters, since the next such
        # request writes it again. A queue would be the shape used for keys
        # and would be more than this needs, because the newest value is as
        # good as the oldest and only one of them is ever reported.
        self.port_notice = None
        # Every refused `Origin`, for the receive loop to report: the origin
        # sent, the `Host` it was judged against in the open case and None
        # otherwise, the origins that would have been taken, and the route.
        # A queue rather than the port's single slot, because each refusal is
        # accounted for and a slot would fold two between turns of the loop
        # into one. Bounded, with what does not fit counted under the lock, so a
        # request thread never waits on it and it never grows.
        self.origin_notices = queue.Queue(maxsize=ORIGIN_NOTICE_MAX)
        self.origins_unkept = 0
        self._unkept_lock = threading.Lock()
        self._httpd = None
        self._thread = None

    def track(self, thread):
        with self._handlers_lock:
            self.handlers.add(thread)

    def untrack(self, thread):
        with self._handlers_lock:
            self.handlers.discard(thread)

    def note_origin(self, refusal):
        """Leave a refused origin for the receive loop. Never blocks."""
        try:
            self.origin_notices.put_nowait(refusal)
        except queue.Full:
            with self._unkept_lock:
                self.origins_unkept += 1

    def take_origin_notices(self):
        """Every refusal waiting, oldest first, and how many did not fit.

        Called by the receive loop and by nothing else, so the queue has one
        reader and the count one resetter.
        """
        taken = []
        while True:
            try:
                taken.append(self.origin_notices.get_nowait())
            except queue.Empty:
                break
        with self._unkept_lock:
            unkept, self.origins_unkept = self.origins_unkept, 0
        return taken, unkept

    @property
    def url(self):
        # The address from --web-url comes first of all, since it is the one
        # a browser is actually going to open; the port this listens on is
        # the proxy's business and appears nowhere in it.
        if self.public:
            return "%s/t/%s/" % (self.public, self.token)
        # Otherwise a name given with --web-host is the one to print, because
        # it was given so that this URL would work from another machine.
        # Failing that, a wildcard bind is every address, which is no use in a
        # URL, so the one printed names the loopback address: it is the one
        # that certainly works and the one somebody on this machine should be
        # using anyway.
        if self.hosts:
            shown = in_url(self.hosts[0])
        else:
            shown = self.bound_addr
            if shown in ("0.0.0.0", "", "::"):
                shown = "127.0.0.1"
        return "http://%s:%d/t/%s/" % (shown, self.port, self.token)

    def bind(self):
        """Claim the port without answering anything yet.

        Split from serving because the caller needs the URL before it can build
        the greeting a browser is met with, and the greeting has to be in place
        before the first browser can arrive. Binding settles the URL; serving
        is what lets somebody ask for it. Between the two the caller has as
        long as it likes.

        Raises OSError when the port is taken.
        """
        self._httpd = _Server((self.bind_addr, self.port), _Handler)
        self._httpd.site = self
        # Read back what was actually bound rather than what was asked for. The
        # port may have been chosen by the operating system, which is what the
        # suite does, and the address may have been given as a name, which is
        # what somebody writing `--web-bind localhost` does. Both matter later:
        # the port is checked against every Host header, and the address is
        # what decides whether this is a loopback bind worth saying nothing
        # about or a routable one worth warning about, and with it whether
        # the Host check compares names at all.
        self.bound_addr, self.port = self._httpd.server_address[:2]
        self.restricted = hosts_restricted(self.bound_addr, self.hosts)
        return self.url

    def serve(self):
        """Start answering. Returns the URL, as `bind` did."""
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        name="nettail-web", daemon=True)
        self._thread.start()
        return self.url

    def start(self):
        """Bind and serve in one go, for a caller with no greeting to set."""
        self.bind()
        return self.serve()

    def stop(self, timeout=2.0):
        """Let every watcher finish, then close.

        Called after the exit summary has been published, so that the last
        thing a browser is handed is the report rather than a connection that
        died in the middle of one. `server_close` joins nothing by itself and
        the threads are daemons, so without this the interpreter is free to
        exit while a writer is halfway through a frame.
        """
        self.bus.close()
        deadline = time.time() + timeout
        for thread in list(self.watching):
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            thread.join(remaining)
        if self._httpd is not None:
            # shutdown() only means anything once serve_forever is running, so
            # a server that was bound and never served is closed and no more.
            if self._thread is not None:
                self._httpd.shutdown()
            self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(1.0)
        # Nothing new is accepted now, so wait for what was already being
        # answered, within the same deadline. A request refused for its
        # origin during this notes it before its thread ends, which is what
        # lets the report made after this call be the last word.
        with self._handlers_lock:
            answering = list(self.handlers)
        for thread in answering:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            thread.join(remaining)
