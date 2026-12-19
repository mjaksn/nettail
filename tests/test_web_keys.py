"""Keys arriving from a browser, through the real receive loop.

Follows `test_keys_end_to_end`: a scripted socket and a scripted keyboard, with
`main()` driven for real. What differs is where the keys come from. They are
put on the queue a browser's POST would put them on, and the check is that they
reach the same dispatch and move the same state.

Also pins the two `--json` interactions, which are the ones nobody would notice
going wrong: the clear key must not put escape codes into a machine-readable
stream, and pause must hold the browser view without holding stdout.
"""
import argparse
import io
import json
import os
import queue
import socket
import sqlite3
import struct
import sys
import tempfile
import time
from datetime import datetime

from harness import FakeTTY, check, finish, plain
from lanname import Resolver

import nettail as main
from nettail import country, search, web
from nettail.display import COLUMNS, ENDPOINT_WIDTH, FLAGS_WIDTH, web_columns
from nettail.keys import (
    KEY_CHARS,
    KEYS,
    WEB_EXCLUDED,
    WEB_UNLISTED,
    web_buttons,
    web_keys,
)
from nettail.search import Position, Query, Result
from nettail.store import FlowStore
from nettail.web import in_container, url_endpoint, web_url_arg

V5_HDR = struct.Struct("!HHIIIIBBH")
V5_REC = struct.Struct("!4s4s4sHHIIIIHHBBBBHHBBH")


def v5_packet(seq, count=2):
    pkt = V5_HDR.pack(5, count, 100000, int(time.time()), 0, seq, 0, 0, 0)
    for i in range(count):
        pkt += V5_REC.pack(
            bytes([192, 168, 1, 10 + i]), bytes([8, 8, 8, 8]), bytes([192, 168, 1, 1]),
            1, 2, 12, 1500, 90000, 100000, 51000 + i, 443, 0,
            0x18, 6, 0, 0, 0, 24, 24, 0)
    return pkt


# v5_packet's datagram with documentation addresses, for the runs that name an
# address (a hosts file has to) or that should not carry a real one.
def doc_packet(seq, count=2):
    pkt = V5_HDR.pack(5, count, 100000, int(time.time()), 0, seq, 0, 0, 0)
    for i in range(count):
        pkt += V5_REC.pack(
            bytes([192, 0, 2, 10 + i]), bytes([198, 51, 100, 9]),
            bytes([192, 0, 2, 1]),
            1, 2, 12, 1500, 90000, 100000, 51000 + i, 443, 0,
            0x18, 6, 0, 0, 0, 24, 24, 0)
    return pkt


# -- what a browser is allowed to press ---------------------------------

listed = {key for key, _doc in KEYS}
pressable = {key for key, _doc in web_keys()}
buttoned = {key for key, _doc in web_buttons()}

# Being pressable and being worth a button are two questions, and two tables.
check("every excluded key is a real key", set(WEB_EXCLUDED) <= listed)
check("and so is every unlisted one", set(WEB_UNLISTED) <= listed)
check("the browser may press everything but the excluded",
      pressable == listed - set(WEB_EXCLUDED))
check("the quit key is not among them", "esc" not in pressable)
check("but the help key is", "?" in pressable)

check("the buttons are a subset of what may be pressed", buttoned <= pressable)
# A button reading "this list" beside the list would be absurd, so the help key
# has none. It stays pressable, because somebody who knows the program will
# reach for it out of habit and it costs nothing to answer.
check("and leave out the help key", "?" not in buttoned)
check("keeping everything else", buttoned == pressable - set(WEB_UNLISTED))
check("the terminal listing still shows every key, browser or not",
      len(KEYS) == len(pressable) + len(WEB_EXCLUDED))


# Every search a run's fake socket could not put on the queue, across every
# run in this suite. Checked to be empty once the last search has been drawn.
SEARCHES_DROPPED = []


def run(web_presses, packets, argv=(), rounds=400, settle=0.0, gap=None,
        keyboard=None, presses=(), window=None, port_notices=(),
        origin_notices=(), late_origins=(), asks=(),
        filters=(), restore_after=None, history_before=None,
        history_term="", searches=(), watching=True, resolver_class=None):
    """Drive main() with keys arriving as if from a browser.

    `web_presses` is a list of (after_n_polls, key, value). The queue is filled
    from the fake socket's poll counter so a press can be timed against the
    flows, which is what makes pause and resume observable.

    `settle` waits that long once the packets have run out. The status clock
    only strikes every REPAINT_INTERVAL, and these runs are over in a few
    milliseconds, so without it the only status a test sees is the one
    published before the first datagram arrived.

    `keyboard` is True or False to say whether the run has a terminal
    keyboard, which is what decides whether the banner offers the q key, and
    None to let it work that out for itself as it normally would.

    `presses` are keys arriving from the terminal rather than from a browser,
    which is the only way to reach a key that a browser is not allowed to
    press. They are handed over one per pass round the loop, in order.

    `asks` are questions about a flow, as (after_n_polls, ask, serial, ends),
    put on the queue a browser's POST to the detail route would put them on.
    Timed against the poll counter like the presses, because an ask is only
    worth answering once some flows have gone by: the serial the page would
    have clicked is the one the collector stamped on a flow it published.

    `filters` are terms set on the watcher's filter, as (after_n_polls, term),
    straight on the feed the way the filter route sets them.

    `port_notices` are ports a request thread would have noted, timed against
    the poll counter the same way `web_presses` are. They stand in for a
    request whose Host named another port, which cannot be made to arrive
    here: the fake interface answers nothing.

    `origin_notices` are the same for a refused `Origin`, as (after_n_polls,
    (origin, host, candidates, route)), the record a request thread would
    leave, and an (after_n_polls, count) pair in place of the record stands
    for that many refusals that did not fit the queue. `late_origins` are
    records the server notes as it is stopped, after the loop has ended.

    `window` is a (columns, lines) pair to run with, set through the two
    environment variables `shutil.get_terminal_size` reads before it asks the
    operating system anything. A suite has no terminal, so anything that
    measures one is otherwise answered with zeros, and a key whose whole job
    is to decide whether something fits would always decide that it does
    not.

    Stubbed rather than arranged for real, in both directions. Arranging for
    one means a stdin that claims to be a terminal, which is enough on Windows
    and not on a platform where starting the keyboard also wants termios on a
    real file descriptor. Arranging for none means being sure nothing has left
    a terminal on stdin, which is not this suite's to be sure of: run.py gives
    each suite its own process and a terminal can be inherited into it, so a
    check that read the ambient answer passed alone and failed in the runner.

    `gap` is a (drop_after_n_polls, take_back_after_n_polls) pair, timed the
    same way, and stands in for a tab that goes to the background: the client
    is given up, flows go by with nobody watching, and a second one arrives in
    its place. The greeting is recorded at both ends so a check can compare
    them. Each end waits a repaint interval first, so that there is a status
    from before the gap and a status after it rather than neither.

    `searches` are drawn searches waiting for the receive loop, as
    (after_n_polls, job), put on the queue the fake interface was handed as
    `searches` the way a request thread puts a `web.SearchJob` there. A job's
    answer is left on its own `reply` queue for a check to read.

    `watching` False leaves the run with nobody on the stream at all, which is
    the ordinary state while a search is drawn: the search page holds no
    stream, and a live tab in the background has given its own up.

    `resolver_class` stands in for lanname's `Resolver`, so that a check can
    count what the resolver was asked.
    """
    waited = []
    queued = list(web_presses)
    asked = list(asks)
    searching = list(searches)
    filtering = list(filters)
    noticed = list(port_notices)
    refusals = list(origin_notices)
    waiting = list(packets)
    seen = {}

    class FakeSocket:
        calls = 0

        def __init__(self, *a, **kw):
            pass

        def setsockopt(self, *a):
            pass

        def bind(self, *a):
            pass

        def settimeout(self, value):
            seen["timeout"] = value

        def close(self):
            pass

        def recvfrom(self, _n):
            FakeSocket.calls += 1
            for press in list(queued):
                if press[0] <= FakeSocket.calls:
                    queued.remove(press)
                    seen["site"].keys.put_nowait((press[1], press[2]))
            for question in list(asked):
                if question[0] <= FakeSocket.calls:
                    asked.remove(question)
                    seen["site"].asks.put_nowait(question[1:])
            for entry in list(searching):
                if entry[0] <= FakeSocket.calls:
                    searching.remove(entry)
                    # A run handed no queue has nowhere for a search to go,
                    # and a check then finds no reply rather than a crash.
                    # A full one is a loop that is not draining it, and is
                    # met the way the search route meets it, by putting
                    # nothing there, so that the check for an answer is the
                    # one that fails and says which. Kept as well, across
                    # every run, so that a search dropped for want of room
                    # fails a check of its own even where nothing reads
                    # that job's answer.
                    try:
                        if seen["site"].searches is not None:
                            seen["site"].searches.put_nowait(entry[1])
                    except queue.Full:
                        SEARCHES_DROPPED.append(entry[1])
                    seen["watched_while_searching"] = seen["site"].bus.active
            for wanted in list(filtering):
                if wanted[0] <= FakeSocket.calls:
                    filtering.remove(wanted)
                    seen["site"].bus.set_filter(seen["client"].id, wanted[1])
            for note in list(noticed):
                if note[0] <= FakeSocket.calls:
                    noticed.remove(note)
                    seen["site"].port_notice = note[1]
            for refusal in list(refusals):
                if refusal[0] <= FakeSocket.calls:
                    refusals.remove(refusal)
                    if isinstance(refusal[1], int):
                        seen["site"].origins_unkept += refusal[1]
                    else:
                        seen["site"].origin_notices.append(refusal[1])
            if gap is not None:
                bus = seen["site"].bus
                if FakeSocket.calls == gap[0] - 1:
                    # The status clock is read at the top of the loop, so the
                    # wait goes on the poll before the one that gives the
                    # client up. Waited for here, it would be the greeting
                    # that got recorded first and the status that followed it.
                    time.sleep(main.REPAINT_INTERVAL + 0.1)
                elif FakeSocket.calls == gap[0]:
                    seen["hello_before_gap"] = bus.hello()
                    bus.unsubscribe(seen["client"])
                    seen["client"] = None
                elif FakeSocket.calls == gap[1]:
                    term = None
                    after = None
                    if restore_after is not None:
                        after = restore_after(seen)
                    if after is None:
                        seen["client"] = bus.subscribe(term=term)
                    else:
                        # As a stream asks: blocked until the receive loop has
                        # read the store and released it, which it does on
                        # its next pass. This poll ends empty so that pass
                        # comes before the next packet; on a real run either
                        # order can happen and neither loses a flow, but only
                        # this one keeps the split the checks below count.
                        seen["client"] = bus.subscribe_blocked(term=term)
                        seen["site"].lookups.put_nowait(
                            ("after", seen["client"], after, term or "",
                             None))
                    if history_before is not None:
                        # And a scroll up, asked the way the history route
                        # asks it, behind the replay so both are answered on
                        # the same pass.
                        seen["site"].lookups.put_nowait(
                            ("before", seen["client"], history_before,
                             history_term or term or "", 41))
                    seen["hello_after_gap"] = bus.hello()
                    time.sleep(main.REPAINT_INTERVAL + 0.1)
                    if after is not None:
                        raise socket.timeout
            if FakeSocket.calls > rounds:
                raise KeyboardInterrupt
            if waiting:
                return waiting.pop(0), ("10.0.0.1", 2055)
            if settle and not waited:
                waited.append(True)
                time.sleep(settle)
            raise socket.timeout

    class FakeInterface:
        """Stands in for the server: the queue, and nothing that binds a port."""

        def __init__(self, bus, keys, allowed, **kw):
            self.bus = bus
            self.keys = keys
            # The second queue a request thread may put something on. Held
            # here for the same reason the key queue is: a check drives the
            # receive loop by filling it, and nothing binds a port.
            self.asks = kw.get("asks")
            self.allowed = allowed
            self.readonly = kw.get("readonly", False)
            self.port = 2056
            self.token = "test-token"
            self.url = "http://127.0.0.1:2056/t/test-token/"
            self.asked_for = kw.get("bind", "127.0.0.1")
            self.bound_addr = self.asked_for
            # The names the banner's reach note is asked about, which the
            # real server holds with the name from --web-url among them.
            public = kw.get("public")
            named = list(kw.get("hosts", ()))
            if public:
                named.append(url_endpoint(web_url_arg(public))[0])
            self.hosts = tuple(named)
            self.stopped = False
            self.serving = False
            self.port_notice = None
            self.origin_notices = []
            self.origins_unkept = 0
            self.public = kw.get("public")
            # The third, where a tab back from the background asks for the
            # flows it missed and a tab scrolling up asks for older ones. The
            # receive loop answers both from the store, which is that
            # thread's, so a check puts the ask here the way a request would.
            self.lookups = kw.get("lookups")
            self.store_enabled = self.lookups is not None
            # The fourth, where a search's records wait to be drawn, with the
            # store it reads and the columns its answers carry.
            self.searches = kw.get("searches")
            self.store_path = kw.get("store_path")
            self.columns = kw.get("columns")
            seen["site"] = self

        def take_origin_notices(self):
            taken, self.origin_notices = self.origin_notices, []
            unkept, self.origins_unkept = self.origins_unkept, 0
            return taken, unkept

        # Bound and serving are two steps for a reason: the greeting has to be
        # set between them, so a browser can never arrive before there is one.
        def bind(self):
            # A real bind reads the address back off the socket, which turns a
            # name into the address it resolved to. The warning about exposing
            # this network's traffic is decided from that, so a fake that kept
            # the name would test the wrong thing.
            try:
                self.bound_addr = socket.gethostbyname(self.asked_for)
            except OSError:
                self.bound_addr = self.asked_for
            return self.url

        def serve(self):
            self.serving = True
            seen["greeting_when_serving"] = self.bus.hello()
            # A watcher, so that the tees publish. Everything they hand it is
            # drained at the end of the run and read back as `prose`.
            if watching:
                seen["client"] = self.bus.subscribe()
            return self.url

        def start(self):
            self.bind()
            return self.serve()

        def stop(self, timeout=2.0):
            self.stopped = True
            # A refusal noted while the server was still answering, after
            # the receive loop's last turn, which only the report made after
            # stop can catch.
            self.origin_notices.extend(late_origins)

    typed = list(presses)

    class FakeKeyboard(main.cli.Keyboard):
        def start(self):
            self.enabled = bool(keyboard)
            return self.enabled

        def stop(self):
            self.enabled = False

        def poll(self):
            return typed.pop(0) if typed else None

    FakeSocket.calls = 0
    real_socket, real_web = socket.socket, main.cli.WebInterface
    real_keyboard = main.cli.Keyboard
    real_resolver = main.cli.Resolver
    real_argv, real_out, real_err = sys.argv, sys.stdout, sys.stderr
    socket.socket = FakeSocket
    main.cli.WebInterface = FakeInterface
    if keyboard is not None:
        main.cli.Keyboard = FakeKeyboard
    if resolver_class is not None:
        main.cli.Resolver = resolver_class
    out, err = io.StringIO(), FakeTTY()
    sys.argv = ["nettail", "--web", "--resolve", "off"] + list(argv)
    sys.stdout, sys.stderr = out, err
    real_window = {name: os.environ.get(name) for name in ("COLUMNS", "LINES")}
    if window is not None:
        os.environ["COLUMNS"], os.environ["LINES"] = (str(n) for n in window)
    try:
        main.cli.main()
    finally:
        for name, was in real_window.items():
            if was is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = was
        socket.socket = real_socket
        main.cli.WebInterface = real_web
        main.cli.Keyboard = real_keyboard
        main.cli.Resolver = real_resolver
        sys.argv, sys.stdout, sys.stderr = real_argv, real_out, real_err
    seen["out"] = out.getvalue()
    seen["err"] = err.getvalue()
    # What the browser was sent, in order. The prose kinds are what most of
    # these checks are about; the flows are here so a check can count them.
    events = []
    if seen.get("client") is not None:
        events = seen["site"].bus.drain(seen["client"])[0]
    seen["events"] = events
    seen["prose"] = [(payload["kind"], payload["text"])
                     for kind, payload in events if kind == "prose"]
    seen["flows"] = [payload for kind, payload in events if kind == "flow"]
    seen["details"] = [payload for kind, payload in events if kind == "detail"]
    return seen


# -- a key from a browser reaches the dispatch --------------------------

result = run([(2, "e", None)], [v5_packet(0)], argv=["--flow-store", "off"])
check("the socket waits the short time when the web interface is up",
      result["timeout"] == 0.25)
# The store lookup queue is what tells the server there is a store, so a run
# that turned it off hands over none: handed over regardless, every such run
# advertised a replay and a scroll back it could not make.
check("a run with the store off gives the server nothing to look things up on",
      result["site"].lookups is None)
check("a browser key is answered",
      "showing only flows with a public endpoint" in plain(result["err"]))
check("and the server is stopped on the way out", result["site"].stopped is True)

# The m key is the only one that asks a question. At a terminal it blocks on a
# typed line; from a browser the value arrives with the key, which is what the
# bound default argument in the drain is for.
result = run([(2, "m", "5M")], [v5_packet(0)])
check("a key that takes a value uses the one that came with it",
      "size scale fixed at 5.0M" in plain(result["err"]), result["err"][-200:])

result = run([(2, "m", "not-a-size")], [v5_packet(0)])
check("and a bad value is refused without stopping anything",
      "size scale unchanged" in plain(result["err"]))

# -- pause holds the browser view, and stdout goes on ------------------

result = run([(2, " ", None)], [v5_packet(0), v5_packet(2)], argv=["--json"])
lines = [line for line in result["out"].splitlines() if line.strip()]
check("under --json every flow still reaches stdout while paused",
      len(lines) == 4, "%d lines" % len(lines))
check("and stdout is still parseable json",
      all(line.startswith("{") and line.endswith("}") for line in lines))

# -- the clear key does not corrupt a machine readable stream ----------

result = run([(2, "x", None)], [v5_packet(0)], argv=["--json"])
check("the clear key writes no escape codes to stdout under --json",
      "\033[2J" not in result["out"] and "\033[H" not in result["out"],
      repr(result["out"][:80]))
check("and stdout is nothing but flows",
      all(line.startswith("{") for line in result["out"].splitlines()
          if line.strip()))

# Without --json either, because stdout here is a pipe rather than a terminal,
# which is what a collector run as a service has and what the browser reaches.
# Clearing a screen that is not there only puts the escapes in the capture. The
# terminal case, where the key does clear, is test_keys and test_keys_end_to_end.
result = run([(2, "x", None)], [v5_packet(0)])
check("nor into a redirected stdout without --json",
      "\033[2J" not in result["out"] and "\033[H" not in result["out"],
      repr(result["out"][:80]))

# -- the greeting is in place before anything can ask for it -------------
#
# A browser is handed the greeting once and builds its table head and its
# buttons from it. One that arrived while the greeting was still empty would
# render every flow into no columns for the rest of the session, and nothing
# would ever correct it, so the order here is load-bearing rather than tidy.

result = run([], [v5_packet(0)])
greeting = result["greeting_when_serving"]
check("the server does not answer until the greeting exists",
      greeting.get("columns") is not None)
check("which carries the columns", greeting["columns"][0]["name"] == "TIME")
check("and the keys", any(k["key"] == "s" for k in greeting["keys"]))
check("and the banner, so a late arrival still gets one",
      "Listening for NetFlow" in plain(greeting["banner"]))

# -- the columns are COLUMNS, all of them and nothing else ---------------
#
# The page builds its head and the colgroup that lays the table out from
# what arrives here, so a column widened or renamed in display.py has to
# reach a browser without anybody editing web.html. Nothing held the two to
# each other before this: the check above reads one name out of the first
# column, which a greeting built from a list that had gone stale behind it
# would pass just as happily.
#
# Compared whole rather than field by field, so that a key added here and
# not there fails too. The page reads `width` and `wrap` and would lay the
# table out silently wrong on either.
check("the greeting carries every column and no others",
      len(greeting["columns"]) == len(COLUMNS),
      "%d != %d" % (len(greeting["columns"]), len(COLUMNS)))
for sent, (name, width, align, _gap) in zip(greeting["columns"], COLUMNS, strict=True):
    # FLAGS is the one column COLUMNS gives no width, having nothing padded
    # against it on a terminal, and FLAGS_WIDTH is what the table sizes it
    # by instead. Written the same way here as in `display.web_columns`
    # deliberately: if the fallback moves, this has to be read again rather
    # than pass.
    want = {"name": name, "align": align,
            "wrap": width >= ENDPOINT_WIDTH,
            "width": width or FLAGS_WIDTH}
    check("the %s column arrives as display.py has it" % (name or "arrow"),
          sent == want, "%r != %r" % (sent, want))

# And as text, in the order of its keys, because dict equality ignores that
# order and the columns moved into `display.web_columns` with the promise
# that the greeting would come out exactly as it did when cli.py built it.
before_move = [{"name": name, "align": align, "wrap": width >= ENDPOINT_WIDTH,
                "width": width or FLAGS_WIDTH}
               for name, width, align, _gap in COLUMNS]
check("the greeting's columns are byte for byte what they were",
      json.dumps(greeting["columns"]) == json.dumps(before_move),
      json.dumps(greeting["columns"]))

# -- the one line the two readers are not shown alike --------------------
#
# The QR key is kept back from a browser, so the line pointing at it is kept
# back too: offering it would advertise something the control route then
# refuses, which is the objection the ? listing already answers for the escape
# key. The banner is therefore rendered twice, and this is the difference. It
# is worth pinning in both directions, because the failure that costs anything
# is the quiet one, where both copies come out the same and nobody notices
# which.

result = run([], [v5_packet(0)], keyboard=True)
terminal = plain(result["err"])
greeting = plain(result["greeting_when_serving"]["banner"])
check("the terminal is told about the q key", "press q for a QR code" in terminal,
      repr(terminal[:400]))
check("the browser is not", "press q for a QR code" not in greeting,
      repr(greeting[:400]))
check("and is still given the rest of the banner",
      "Listening for NetFlow" in greeting and "Web interface" in greeting)

# Without a keyboard there is nothing to press, so neither reader is told.
result = run([], [v5_packet(0)], keyboard=False)
check("a run with no keyboard tells nobody about the key",
      "press q for a QR code" not in plain(result["err"])
      and "press q for a QR code"
      not in plain(result["greeting_when_serving"]["banner"]))

# -- a Host naming another port is reported, once ------------------------
#
# The refusal happens on a request thread and says nothing to the browser,
# deliberately, since telling it apart from a wrong token would tell somebody
# probing which half they had right. The reader at the terminal is owed more,
# and this is where they get it: on the receive thread, because a line written
# from a request thread lands inside the scroll region and takes the pinned
# header and the status bar with it.
#
# Once a run, and that is the part worth pinning. It is a fact about how the
# collector was started rather than about the request, so a second telling
# says nothing, and one per request would hand anyone who can reach the port a
# way to scribble over the display for as long as they liked.

result = run([], [v5_packet(0)] * 4, port_notices=[(2, 9000)])
err = plain(result["err"])
check("a port mismatch is reported on stderr", "asked for port 9000" in err,
      repr(err[-300:]))
check("naming the port actually being served", "listening on 2056" in err)
check("and the flag that settles it", "--web-port 9000" in err)
check("nothing about it reaches stdout, where the flows are",
      "9000" not in result["out"])
check("nor the browser, which was told 404 and nothing else",
      not any("9000" in text for _kind, text in result["prose"]))

result = run([], [v5_packet(0)] * 8, port_notices=[(2, 9000), (4, 9000),
                                                   (6, 9001)])
err = plain(result["err"])
check("three refusals are still reported once",
      err.count("asked for port") == 1, str(err.count("asked for port")))
check("and it is the first of them that is reported",
      "asked for port 9000" in err and "9001" not in err)

# Behind --web-url the receive loop hands the flag's value to the note, which
# then asks whether it names the address opened instead of suggesting it.
result = run([], [v5_packet(0)] * 4,
             argv=["--web-url", "https://flows.example.com"],
             port_notices=[(2, 9000)])
err = plain(result["err"])
check("a port mismatch behind --web-url quotes the flag's value",
      "--web-url (https://flows.example.com)" in err, repr(err[-400:]))
check("and does not tell the reader to pass it", "pass --web-url" not in err)

result = run([], [v5_packet(0)] * 4)
check("a run nothing was refused in says nothing",
      "asked for port" not in plain(result["err"]))
check("about an origin either",
      "Origin" not in plain(result["err"])
      and "refused origin" not in plain(result["err"]))

# A refused Origin is reported on stderr as a refused port is, and unlike
# the port it is reported more than once a run. The first is explained in
# full, with what was sent and what would have been taken; a few after it get
# a line each in every stretch of ORIGIN_WINDOW seconds and the rest are
# counted, because the token a refusal needs is also held by a --web-readonly
# watcher. The case that prompted it is a proxy whose Host and Origin
# disagree, so the open case, with the Host the origin was judged against, is
# the one driven.
PROXY_REFUSAL = ("http://flowbox:2056", "nettail.example.com:2056",
                 ["http://nettail.example.com:2056"], "key")
result = run([], [v5_packet(0)] * 10,
             origin_notices=[(2, PROXY_REFUSAL), (4, PROXY_REFUSAL),
                             (6, ("http://later:2056", None, [], "detail")),
                             (8, 5)])
err = plain(result["err"])
check("a refused origin is reported on stderr",
      "its Origin, http://flowbox:2056," in err, repr(err[-600:]))
check("with the route it was refused on", "to /key was refused" in err)
check("naming the origin that would have been taken",
      "It takes http://nettail.example.com:2056." in err)
check("and the Host it was judged against",
      "which was nettail.example.com:2056" in err)
check("and the flag for a proxy, with none given", "--web-url" in err)
check("the explanation is given once",
      err.count("was refused with 403") == 1,
      str(err.count("was refused with 403")))
check("and every later refusal gets a line of its own",
      "refused origin http://flowbox:2056 on /key (403)" in err
      and "refused origin http://later:2056 on /detail (403)" in err, err)
check("so three refusals make one explanation and two lines",
      err.count("refused origin ") == 2, str(err.count("refused origin ")))
check("and refusals that did not fit the queue are counted, not lost",
      "and 5 more refused for their origin" in err, repr(err[-300:]))
check("nothing about it reaches stdout", "flowbox" not in result["out"])
check("nor the browser, which was told bad origin and nothing else",
      not any("flowbox" in text for _kind, text in result["prose"]))

# Two places report refusals and each is pinned on its own. The receive loop
# reports while the run is going, so its note comes before the exit summary;
# the report after the server stops catches what arrived after the loop's last
# turn, so that note comes after it.
SUMMARY = "Summary"
result = run([], [v5_packet(0)] * 4, origin_notices=[(2, PROXY_REFUSAL)])
err = plain(result["err"])
check("a refusal during the run is reported before the summary",
      SUMMARY in err and 0 <= err.find("was refused with 403") < err.find(SUMMARY),
      repr(err[-600:]))
result = run([], [v5_packet(0)] * 4, late_origins=[PROXY_REFUSAL])
err = plain(result["err"])
check("one noted as the server stops is reported after it",
      SUMMARY in err and err.find("was refused with 403") > err.find(SUMMARY),
      repr(err[-600:]))

# The receive loop hands --web-url to the note, so a run already behind one is
# not told to pass it, and is told instead that it may not be the address the
# browser opened.
result = run([], [v5_packet(0)] * 4,
             argv=["--web-url", "https://flows.example.com"],
             origin_notices=[(2, ("https://other.example.com", None,
                                  ["https://flows.example.com"], "key"))])
err = plain(result["err"])
check("behind --web-url a refused origin is not told to pass it",
      "was refused with 403" in err and "pass --web-url" not in err,
      repr(err[-400:]))
check("and is told the flag may not be the address opened",
      "--web-url (https://flows.example.com) is not the address" in err)

# The banner's line about putting this machine's address in place of
# 127.0.0.1 is asked about the server's names, which hold the --web-url name,
# so a wildcard bind behind a proxy prints the proxy's address and nothing
# about substituting one. Without the flag the line is there, outside a
# container, which is the one place it is meant to be left out.
REACH = "put this machine's address or name in place of 127.0.0.1"
plain_run = plain(run([], [v5_packet(0)] * 2,
                      argv=["--web-bind", "0.0.0.0"])["err"])
check("a wildcard bind with no name says how to reach it from elsewhere",
      (REACH in plain_run) != in_container(), repr(plain_run[:400]))
proxied_run = plain(run([], [v5_packet(0)] * 2,
                        argv=["--web-bind", "0.0.0.0", "--web-url",
                              "https://flows.example.com"])["err"])
check("and behind --web-url it does not", REACH not in proxied_run,
      repr(proxied_run[:400]))


# -- and pressing it draws the symbol, on the terminal only --------------
#
# The only route to this key is a terminal, since a browser may not press it,
# so it is the only key here that has to be pressed the other way to be
# reached at all. What that covers is the wiring between the dispatch and the
# encoder, which nothing else touches: the URL it is handed, the window it
# measures, and the stream it writes to.

result = run([], [v5_packet(0)], keyboard=True, presses=["q"],
             window=(80, 40), argv=["--hide-status"])
terminal = plain(result["err"])
check("pressing q draws a symbol on the terminal", "█" in terminal,
      repr(terminal[-200:]))
check("with the URL under it, which is the URL the interface printed",
      "http://127.0.0.1:2056/t/test-token/" in terminal)
check("and none of it goes to stdout, where the flows are",
      "█" not in result["out"])
check("nor to the browser, which may not press the key",
      not any("█" in text for _kind, text in result["prose"]))

# -- the status bar does not draw itself into a json stream --------------
#
# The x key was given this guard; the b key was not, and it draws on stdout.

result = run([(2, "b", None)], [v5_packet(0)], argv=["--json"])
check("the b key writes no scroll region to stdout under --json",
      "\033[" not in result["out"], repr(result["out"][:80]))
check("and stdout is still nothing but flows",
      all(line.startswith("{") for line in result["out"].splitlines()
          if line.strip()))

# -- the ? listing offers each view only the keys it can press -----------

result = run([(2, "?", None)], [v5_packet(0)])
check("the terminal listing still names every key",
      "esc" in plain(result["err"]))

listings = [text for kind, text in result["prose"] if kind == "keys"]
check("the browser is sent a listing of its own", len(listings) == 1,
      "%d sent" % len(listings))
if listings:
    shown = plain(listings[0])
    check("which leaves out the key it cannot press", "esc" not in shown)
    check("and keeps the ones it can, the help key included",
          all(key in shown for key, _doc in web_keys()))

check("the control route takes the help key",
      KEY_CHARS.get("?", "?") in result["site"].allowed)
check("and the quit key it does not",
      KEY_CHARS.get("esc") not in result["site"].allowed)

# The page decides what to answer from this, not from what has a button.
greeting = result["greeting_when_serving"]
check("the greeting names every pressable key as a character",
      set(greeting["pressable"])
      == {KEY_CHARS.get(k, k) for k, _d in web_keys()},
      repr(greeting["pressable"]))
check("including the help key", "?" in greeting["pressable"])
check("while the buttons leave it out",
      "?" not in [entry["key"] for entry in greeting["keys"]])

# -- --web-bind localhost is a loopback bind ----------------------------
#
# The warning is about exposing this network's traffic to whoever can reach the
# address. Written as a name rather than as digits it is the same bind, and
# saying otherwise would teach a reader to ignore the warning.

result = run([], [v5_packet(0)], argv=["--web-bind", "localhost"])
check("binding by name to loopback draws no exposure warning",
      "not to loopback" not in plain(result["err"]), plain(result["err"])[-200:])
check("and binding to a wildcard still does",
      "not to loopback" in plain(
          run([], [v5_packet(0)], argv=["--web-bind", "0.0.0.0"])["err"]))

# -- the count a hidden tab comes back to --------------------------------
#
# A tab that goes to the background gives up its stream, because a browser that
# is not running goes on buffering what arrives until it is killed for memory.
# It therefore cannot count what it missed: nothing reached it. It asks the
# collector instead, noting this figure when it disconnects and subtracting on
# the way back, so the number it shows is the collector's own.


def statuses(result):
    return [payload for kind, payload in result["events"] if kind == "status"]


def restored(result):
    return [payload for kind, payload in result["events"] if kind == "restore"]


result = run([], [v5_packet(0), v5_packet(2)], settle=0.6)
counts = [s["flows_shown"] for s in statuses(result) if "flows_shown" in s]
check("the status carries a count of flows shown", counts != [])

# Whether the browser has any reason to fetch the flags font. False here,
# because this run asked for no countries, and the page fetches the font on
# the strength of this and nothing else. An eager fetch is what that replaced,
# and it would send 78 KB to every browser watching a run like this one.
marking = [s["countries"] for s in statuses(result) if "countries" in s]
check("the status says whether countries are being marked",
      marking != [], str(len(statuses(result))))
check("and says no for a run with no database to mark from",
      marking and not any(marking), str(marking))
check("and it reaches the total that arrived", counts and max(counts) == 4,
      repr(counts))
check("the greeting carries it too, for a tab that reconnects",
      "flows_shown" in (result["greeting_when_serving"].get("status") or {"": 0})
      or result["greeting_when_serving"].get("status") is None)

# The greeting cannot answer this on its own, and a page that believed it would
# report nothing at all. Publishing stops when the last watcher leaves, so the
# status spliced into a greeting is the one from before the gap: the very
# figure the page noted on its way out. It has to wait for a status frame.

# Every run in this process that names no store writes the default one, which
# the harness puts in this process's temporary home, so a run that counts rows
# has a file of its own or it counts theirs too.
own_store = os.path.join(tempfile.mkdtemp(prefix="nettail-history-"),
                         "flows.sqlite3")
result = run([], [v5_packet(n) for n in (0, 2, 4, 6)], gap=(2, 4), settle=0.6,
             argv=["--flow-store", own_store], restore_after=lambda seen: 2)
before = (result.get("hello_before_gap") or {}).get("status") or {}
after = (result.get("hello_after_gap") or {}).get("status") or {}
check("a figure exists before the gap", before.get("flows_shown", 0) > 0,
      repr(before.get("flows_shown")))
check("and the greeting after the gap repeats it rather than counting it",
      after.get("flows_shown") == before.get("flows_shown"),
      "%r then %r" % (before.get("flows_shown"), after.get("flows_shown")))
counts = [s["flows_shown"] for s in statuses(result) if "flows_shown" in s]
check("while a status frame does carry the figure the gap moved",
      counts and max(counts) > before.get("flows_shown", 0),
      "%r against %r" % (counts, before.get("flows_shown")))
replayed = restored(result)
ids = [f["n"] for f in replayed[0]["flows"]] if replayed else []
payload_counts = [len(p.get("flows", [])) for p in replayed]
check("a tab back from the background is sent stored rows it missed",
      payload_counts == [4] and ids == [3, 4, 5, 6],
      repr(payload_counts + ids))
check("and the live rows after it still arrive only once",
      [f["n"] for f in result["flows"]] == [7, 8],
      repr([f["n"] for f in result["flows"]]))

# A scroll up asks for what is older than the page holds, and is answered on
# the same pass from the same store. Everything before row 3 is rows 1 and 2,
# handed back oldest first, and the walk reached row 1 with nothing older, so
# the cursor says so and `more` says not to ask again.
#
# In a store of its own, for the same reason: the rows before 3 would
# otherwise be whatever the runs above left there.
own_store = os.path.join(tempfile.mkdtemp(prefix="nettail-history-"),
                         "flows.sqlite3")
result = run([], [v5_packet(n) for n in (0, 2, 4, 6)], gap=(2, 4), settle=0.6,
             argv=["--flow-store", own_store], restore_after=lambda seen: 2,
             history_before=3)
older = [p for k, p in result["events"] if k == "history"]
ids = [f["record"]["_ingest_id"] for f in older[0]["flows"]] if older else []
check("a tab scrolling up is sent the stored rows before the one it named",
      len(older) == 1 and ids == [1, 2], repr(ids))
check("with the id it was asked under and the cursor to ask from next",
      older and older[0]["asked"] == 41 and older[0]["before"] == 1,
      repr(older))
check("and told there is nothing older", older and older[0]["more"] is False,
      repr(older))
# Numbered on from the replay's serials, and the live rows that follow are
# numbered on from them: one counter, never reset, whichever path a row took.
check("the older rows are numbered on from the rows before them",
      older and [f["n"] for f in older[0]["flows"]] == [7, 8],
      repr([f["n"] for f in older[0]["flows"]] if older else None))
check("and the live rows after them carry on counting",
      [f["n"] for f in result["flows"]] == [9, 10],
      repr([f["n"] for f in result["flows"]]))

# Under a filter the walk reads every row and keeps the ones the term
# matches, the way the live path matches: each packet's second flow has
# source port 51001 and its first does not. The cursor is the oldest row
# read, not the oldest kept, so the rows that did not match are not read
# again by the next ask.
own_store = os.path.join(tempfile.mkdtemp(prefix="nettail-history-"),
                         "flows.sqlite3")
result = run([], [v5_packet(n) for n in (0, 2, 4, 6)], gap=(2, 4), settle=0.6,
             argv=["--flow-store", own_store], restore_after=lambda seen: 2,
             history_before=7, history_term="51001")
older = [p for k, p in result["events"] if k == "history"]
ids = [f["record"]["_ingest_id"] for f in older[0]["flows"]] if older else []
check("a filtered scroll up is sent only the older rows the term matches",
      len(older) == 1 and ids == [2, 4, 6], repr(ids))
check("with the cursor at the oldest row read rather than the oldest kept",
      older and older[0]["before"] == 1 and older[0]["more"] is False,
      repr(older))

# A stored row is drawn from the time stored with it. The export time is not
# that: it is when the datagram left the exporter, and a flow's own time sits
# before it. A row fetched from the store used to show the export time, so
# scroll-back showed a different clock than the live row had. The store here is
# seeded by hand with one record three days old, which a run keeps because the
# retention window is longer, and the scroll up before row 2 reads only it.
T = time.time() - 3 * 86400
OLD_V5 = {"_received": T, "_timestamp": T - 45.0, "_exporter": "192.0.2.254",
          "_version": 5, "_export_time": int(T), "_uptime": 46000,
          "first_switched": 1000, "last_switched": 2000,
          "src_addr": "192.0.2.7", "dst_addr": "198.51.100.9",
          "src_port": 51000, "dst_port": 443, "proto": 6,
          "octets": 1500, "packets": 12}
own_store = os.path.join(tempfile.mkdtemp(prefix="nettail-history-"),
                         "flows.sqlite3")
seed = FlowStore(own_store, 14)
seed.write(OLD_V5)
seed.close()
result = run([], [doc_packet(n) for n in (0, 2, 4, 6)], gap=(2, 4), settle=0.6,
             argv=["--flow-store", own_store], restore_after=lambda seen: 3,
             history_before=2)
older = [p for k, p in result["events"] if k == "history"]
first = older[0]["flows"][0]["cells"][0] if older and older[0]["flows"] else ""
check("the scroll up reached the seeded row", len(older) == 1
      and [f["record"]["_ingest_id"] for f in older[0]["flows"]] == [1],
      repr(older))
check("a stored row shows the time stored with it",
      plain(first).startswith(
          datetime.fromtimestamp(T - 45).strftime("%H:%M:%S")), repr(first))
check("and not the time its datagram was exported",
      not plain(first).startswith(
          datetime.fromtimestamp(T).strftime("%H:%M:%S")), repr(first))

# A stored row that will not read is skipped by a replay and by a scroll back,
# and said once a run. Each used to raise out of the receive loop, which has no
# handler for it, so a tab back from the background was enough to stop the
# collector. The rows are damaged by hand, since the collector writes every
# record itself, one way each:
#   1  cut short, so it does not decode
#   2  a protocol that is a list, which neither `row_cells` nor the filter's
#      service lookup can take
#   3  a byte that is not UTF-8, which SQLite refused for the whole query
#      when the column was read as text
#   4  a NaN, which decodes and draws and then breaks the page's JSON.parse
#      for every row of the batch it rides in
#   5  sound
# The replay reads from the start and the scroll up from row 6, so each path
# meets all four.
damaged_store = os.path.join(tempfile.mkdtemp(prefix="nettail-damaged-"),
                             "flows.sqlite3")
seed = FlowStore(damaged_store, 14)
for _ in range(5):
    seed.write(OLD_V5)
seed.close()
damage = sqlite3.connect(damaged_store)
damage.execute("UPDATE flows SET record_json = ? WHERE ingest_id = 1",
               (json.dumps(OLD_V5)[:20],))
damage.execute("UPDATE flows SET record_json = ? WHERE ingest_id = 2",
               (json.dumps(dict(OLD_V5, proto=[6])),))
damage.execute("UPDATE flows SET record_json = CAST(x'7b22ff22' AS TEXT) "
               "WHERE ingest_id = 3")
damage.execute("UPDATE flows SET record_json = ? WHERE ingest_id = 4",
               (json.dumps(dict(OLD_V5, ie999=float("nan"))),))
damage.commit()
damage.close()


def over_damage(**kwargs):
    """One run over the damaged store, a crash being a check of its own."""
    try:
        return run([], [doc_packet(n) for n in (0, 2, 4, 6)], gap=(2, 4),
                   settle=0.6, argv=["--flow-store", damaged_store],
                   restore_after=lambda seen: 0, history_before=6,
                   **kwargs), None
    except Exception as exc:  # reported by the check, not the suite's end
        return {"events": [], "err": "", "flows": []}, exc


result, stopped = over_damage()
check("a damaged stored row does not stop the collector", stopped is None,
      repr(stopped))
replayed = restored(result)
replay_ids = [f["record"]["_ingest_id"]
              for payload in replayed for f in payload["flows"]]
check("a replay passes over the damaged rows and sends the sound one",
      5 in replay_ids and not {1, 2, 3, 4} & set(replay_ids),
      repr(replay_ids))
older = [p for k, p in result["events"] if k == "history"]
check("and so does a scroll up, carrying its cursor past them",
      len(older) == 1
      and [f["record"]["_ingest_id"] for f in older[0]["flows"]] == [5]
      and older[0]["before"] == 1 and older[0]["more"] is False,
      repr(older))
# A row passed over takes no serial: the rows either side of it are numbered
# one apart, and no serial is handed out twice across the replay, the scroll
# up and the live rows.
replay_ns = [f["n"] for payload in replayed for f in payload["flows"]]
history_ns = [f["n"] for payload in older for f in payload["flows"]]
every_n = replay_ns + history_ns + [f["n"] for f in result["flows"]]
check("and the rows that are sent are numbered without a gap or a repeat",
      replay_ns == list(range(replay_ns[0], replay_ns[0] + len(replay_ns)))
      if replay_ns else False,
      repr(replay_ns))
check("with no serial handed out twice",
      len(every_n) == len(set(every_n)), repr(every_n))
check("and the terminal is told once, not once a row",
      plain(result["err"]).count("could not be read and was skipped") == 1,
      plain(result["err"])[-400:])
check("naming the row, so that it can be found",
      "stored flow 1 could not be read" in plain(result["err"]),
      plain(result["err"])[-400:])
# Under a filter the walk asks each row what it can be matched on before it
# keeps it, which for row 2 raises too.
result, stopped = over_damage(history_term="443")
older = [p for k, p in result["events"] if k == "history"]
check("a filtered scroll up passes over them as well", stopped is None
      and len(older) == 1
      and [f["record"]["_ingest_id"] for f in older[0]["flows"]] == [5],
      repr(stopped or older))

# The figure has to be flows *shown*, not flows decoded. Under --external-only
# the two differ by a lot, and a count of everything decoded would tell a
# reader they had missed far more than they could ever have seen.
local = V5_HDR.pack(5, 1, 100000, int(time.time()), 0, 0, 0, 0, 0) + V5_REC.pack(
    bytes([192, 168, 1, 10]), bytes([192, 168, 1, 20]), bytes([192, 168, 1, 1]),
    1, 2, 12, 1500, 90000, 100000, 51000, 443, 0, 0x18, 6, 0, 0, 0, 24, 24, 0)
result = run([], [local], argv=["--external-only"], settle=0.6)
counts = [s["flows_shown"] for s in statuses(result) if "flows_shown" in s]
decoded = [s["snap"]["flows"] for s in statuses(result)]
check("a flow the filter hides is decoded", max(decoded) == 1)
check("but is not counted as one a browser would have seen",
      max(counts) == 0, "%r shown against %r decoded" % (counts, decoded))

# -- a flow carries its own identity -------------------------------------
#
# What makes a row clickable. The serial is the collector's own counter and
# means nothing outside the run; the two ends travel beside it so that a row
# whose flow has fallen out of the ring can still be asked about.

result = run([], [v5_packet(0)])
check("every flow published carries a serial",
      result["flows"] and all(isinstance(f.get("n"), int)
                              for f in result["flows"]),
      str([f.get("n") for f in result["flows"]]))
check("and the serials are the order they were published in",
      [f["n"] for f in result["flows"]]
      == list(range(1, len(result["flows"]) + 1)),
      str([f["n"] for f in result["flows"]]))
check("and its two ends, as the decoder spelled them",
      all(f.get("ends") == ["192.168.1.10", "8.8.8.8"]
          or f.get("ends") == ["192.168.1.11", "8.8.8.8"]
          for f in result["flows"]),
      str([f.get("ends") for f in result["flows"]]))
check("beside the cells and the record, which are unchanged",
      all("cells" in f and "record" in f for f in result["flows"]))
# And nothing a filter matches on. The collector does the matching, so a page
# is sent what it asked for and has nothing to look through.
check("and nothing for a page to filter with, since the collector does that",
      all("terms" not in f for f in result["flows"]),
      str([sorted(f) for f in result["flows"]]))

# -- a filter decides what a tab is sent, and what it can click --------------
#
# v5_packet writes two flows a datagram, from 192.168.1.10 and 192.168.1.11,
# so a filter naming the second lets through every other serial. Set on the
# first poll, before the first datagram is decoded, the way a request thread
# would set it on the feed.

result = run([], [v5_packet(0), v5_packet(2)],
             filters=[(1, "192.168.1.11")],
             asks=[(4, 1, 1, ("192.168.1.10", "8.8.8.8")),
                   (4, 2, 2, ("192.168.1.11", "8.8.8.8"))])
check("a filtered tab is sent only the flows its term names",
      [f["n"] for f in result["flows"]] == [2, 4]
      and all(f["ends"][0] == "192.168.1.11" for f in result["flows"]),
      str([(f["n"], f["ends"]) for f in result["flows"]]))
kinds = [kind for kind, _payload in result["events"]]
check("and is told where the filter took effect, ahead of those flows",
      "filter" in kinds and kinds.index("filter") < kinds.index("flow"), str(kinds))
answers = {answer["ask"]: answer for answer in result["details"]}
# The point of doing the matching here. A flow no tab was shown cannot be
# clicked, so keeping it would only be pushing out the records of rows that
# can, which is what a narrow filter used to do.
check("a flow no tab was sent is not kept to be asked about",
      1 in answers and answers[1]["held"] is False, str(sorted(answers)))
check("while one the tab was sent is",
      2 in answers and answers[2]["held"] is True, str(sorted(answers)))

# -- and a browser can ask about one --------------------------------------

result = run([], [v5_packet(0)], asks=[(3, 7, 1, ("192.168.1.10", "8.8.8.8"))])
answers = result["details"]
check("an ask is answered", len(answers) == 1, "%d answers" % len(answers))
if answers:
    answer = answers[0]
    check("with the ask's own id on it", answer["ask"] == 7, str(answer["ask"]))
    check("the flow it asked about is still held", answer["held"] is True)
    check("so the flow and the datagram are both described",
          [s["title"] for s in answer["sections"]] == ["Flow", "Datagram"],
          str([s["title"] for s in answer["sections"]]))
    check("both endpoint panels are filled",
          len(answer["ends"]) == 2
          and all(panel["tables"] for panel in answer["ends"]),
          str([panel["title"] for panel in answer["ends"]]))
    check("and the pair under them", bool(answer["pair"]["tables"]),
          str(answer["pair"]["title"]))
    check("the datagram section carries what the receive loop stamped on",
          all(label in dict(answer["sections"][1]["facts"])
              for label in ("Sequence", "Received here", "Datagram size",
                            "Flows in the datagram", "Sampling in force")),
          str([label for label, _v in answer["sections"][1]["facts"]]))

# A serial the ring never held is the case a reader reaches by clicking a row
# that has scrolled a long way up.
result = run([], [v5_packet(0)],
             asks=[(3, 8, 99999, ("192.168.1.10", "8.8.8.8"))])
answers = result["details"]
check("a serial the collector no longer holds is answered anyway",
      len(answers) == 1 and answers[0]["held"] is False, str(answers))
if answers:
    check("with the endpoint statistics the ask's ends still name",
          all(len(panel["facts"]) > 3 for panel in answers[0]["ends"]),
          str([len(panel["facts"]) for panel in answers[0]["ends"]]))

# -- the new keys in the json line ---------------------------------------
#
# Nothing downstream of the receive loop used to see any of this: the header
# was used to timestamp a flow and then dropped.

result = run([], [v5_packet(11)], argv=["--json"])
lines = [line for line in result["out"].splitlines() if line.strip()]
records = [json.loads(line) for line in lines]
check("a json line carries the export sequence number",
      records and records[0]["_sequence"] == 11, str(records[:1]))
check("and the observation domain", "_domain" in records[0])
check("and when the datagram reached this collector",
      records[0]["_received"] > 1600000000, str(records[0].get("_received")))
check("and the sampling rate in force",
      records[0]["_sampling_rate"] == 1, str(records[0].get("_sampling_rate")))
check("and the exporter's own export time", "_export_time" in records[0])
check("v5, which has one, also carries the exporter uptime",
      records[0]["_uptime"] == 100000, str(records[0].get("_uptime")))
check("while the three that were always there have not moved",
      all(key in records[0] for key in ("_exporter", "_version", "_timestamp")))

# -- how often the dialog asks again --------------------------------------

greeting = run([], [v5_packet(0)])["greeting_when_serving"]
check("the greeting says how often the dialog refreshes",
      greeting["detail_refresh"] == main.DEFAULT_DETAIL_REFRESH,
      str(greeting.get("detail_refresh")))
greeting = run([], [v5_packet(0)],
               argv=["--web-detail-refresh", "1.5"])["greeting_when_serving"]
check("and takes the flag's value when one was given",
      greeting["detail_refresh"] == 1.5, str(greeting.get("detail_refresh")))
greeting = run([], [v5_packet(0)],
               argv=["--web-detail-refresh", "0"])["greeting_when_serving"]
check("and zero, which is the page not asking again at all",
      greeting["detail_refresh"] == 0.0, str(greeting.get("detail_refresh")))

# The flag validates rather than merely parsing. `type=float` alone accepts a
# negative interval, a NaN and an infinity, and all three reach the page as a
# setInterval argument: the first two mean "every frame" and the third means
# the timer never fires while still claiming it will.
for bad in ("-1", "nan", "inf", "-inf", "soon", ""):
    try:
        main.detail_refresh_arg(bad)
        check("a refresh interval of %r is refused" % bad, False, "accepted")
    except argparse.ArgumentTypeError as exc:
        check("a refresh interval of %r is refused" % bad, True, str(exc))
for good, want in (("0", 0.0), ("5", 5.0), ("0.25", 0.25)):
    check("and %r is taken" % good, main.detail_refresh_arg(good) == want)

# -- read only ----------------------------------------------------------

result = run([], [v5_packet(0)], argv=["--web-readonly"])
check("a read-only run offers the browser no keys", result["site"].allowed == set())
check("and says so in the banner", "watching only" in plain(result["err"]))

# -- what a browser draws an active key from ----------------------------
#
# The page used to hold its own list of which keys are settings, of four, so b,
# n, p, g and h never lit however they were pressed and nothing failed. The
# collector answers it now, and these are the checks that it answers at all and
# that a key moves what it reports.

result = run([], [v5_packet(0)], settle=0.6)
reported = [s["toggles"] for s in statuses(result) if "toggles" in s]
check("the status says which keys are showing as on", reported != [])
# Not every button is here and none should be: x, s, l, c and m are acts, and
# an act has nothing to be on. What must hold is the other direction, that
# nothing is reported for a key a browser could not press, since the page looks
# each one up against a button. `test_key_help` holds the settings side.
check("and reports nothing for a key the browser cannot press",
      all(set(t) <= {KEY_CHARS.get(key, key) for key, _doc in web_keys()}
          for t in reported),
      str(sorted(reported[0])) if reported else "none")

# The b key under --json, which is the run with no bar to draw: stdout is
# somebody's data and the bar would be two rows of status in the middle of it.
# This is the case the fix was for. The flag used to stay where it started, so
# the key did nothing anywhere, and a reader pressing it in a browser watched
# their own footer stay exactly where it was.
result = run([(2, "b", None)], [v5_packet(0), v5_packet(2)], settle=0.6,
             argv=["--json"])
after = [s["toggles"]["b"] for s in statuses(result) if "toggles" in s]
check("the b key moves the setting with no terminal bar to draw",
      True in after, str(after))

# -- the lines under a flow ---------------------------------------------
#
# The p and v keys each write a line under the row, and both were built inside
# `render`, which is the terminal's path alone. A browser was handed the cells
# and nothing else, so both keys moved the console and left the page as it was.
# v5 carries no hardware addresses, so v is the one of the two these packets
# can show.

result = run([], [v5_packet(0)])
check("a flow carries no extra lines when neither key is on",
      all(f.get("extra") == [] for f in result["flows"]),
      str([f.get("extra") for f in result["flows"]]))

result = run([(0, "v", None)],
             [v5_packet(0), v5_packet(2), v5_packet(4), v5_packet(6)])
check("the v key is answered",
      "printing every decoded field" in plain(result["err"]))
extras = [f.get("extra") for f in result["flows"] if f.get("extra")]
check("and the fields reach the browser under the flow", extras != [],
      "no flow published a line under it")
check("as one finished line, written in Python",
      all(len(e) == 1 and isinstance(e[0], str) for e in extras),
      str(extras[:1]))
check("holding a field the row has no column for",
      any("=" in e[0] for e in extras), str(extras[:1]))

# -- --resume, through the real receive loop ----------------------------
#
# What `session` does is held in test_resume. What is held here is what main
# does around it, which only a run through main can show: the exit summary kept
# off a browser that is going to see the session carry on, the greeting saying
# which process this is and whether it picked a session up, and the warning
# about a token that will not survive the restart the flag exists for.
resume_store = os.path.join(tempfile.mkdtemp(prefix="nettail-resume-"),
                            "flows.sqlite3")
first_run = run([], [v5_packet(0)] * 3, argv=["--flow-store", resume_store,
                                              "--resume"])
first_greeting = first_run["greeting_when_serving"]
check("the greeting names the process it came from",
      isinstance(first_greeting.get("run"), str) and first_greeting["run"],
      repr(first_greeting.get("run")))
check("and a first run says it resumed nothing",
      first_greeting.get("resumed") is False)
check("under --resume the exit summary stays off the browser",
      not any(kind == "summary" for kind, _text in first_run["prose"]),
      repr([kind for kind, _text in first_run["prose"]]))
check("while the terminal still gets it", "Summary" in plain(first_run["err"]))
check("a resumed run with a made-up token says the URL will not survive",
      "made up for this run" in plain(first_run["err"]))

second_run = run([], [v5_packet(6)] * 2, argv=["--flow-store", resume_store,
                                               "--resume", "--web-token",
                                               "a-kept-token"])
second_greeting = second_run["greeting_when_serving"]
check("the next run is another process",
      second_greeting.get("run") != first_greeting.get("run"))
check("which says it picked the session up",
      second_greeting.get("resumed") is True)
check("and says so in the banner a browser is shown",
      "resumed the session saved" in plain(second_greeting["banner"]))
check("and one given a token says nothing about it",
      "made up for this run" not in plain(second_run["err"]))
check("without --resume the summary still reaches the browser",
      any(kind == "summary"
          for kind, _text in run([], [v5_packet(0)])["prose"]))

# Leaving the flag out means starting afresh now and later. A session left in
# place would come back the next time the flag was given, however stale, and
# without the flows counted in between, so a run not asked to resume lets it
# go and says that it has.
plain_run = run([], [v5_packet(8)], argv=["--flow-store", resume_store])
check("a run not asked to resume lets a saved session go, and says so",
      "was let go" in plain(plain_run["err"]), plain(plain_run["err"])[-400:])
gone = main.store.FlowStore(resume_store, retention_days=7)
check("so that it is not there for the next run that is",
      gone.load_session() is None)
gone.close()

# A session has nowhere to go with the store off. That is said and the run
# goes on, because the two can come from different places, `resume = true` in
# a settings file and `--flow-store off` typed for a throwaway run, and the
# command line is meant to win.
storeless = run([], [v5_packet(0)], argv=["--flow-store", "off", "--resume"])
check("--resume with the store off runs, and says it will not keep a session",
      "will not keep one" in plain(storeless["err"]),
      plain(storeless["err"])[-400:])
check("without saying anything about a token it will not need to keep",
      "made up for this run" not in plain(storeless["err"]))
check("and greets a browser as a run that resumed nothing",
      storeless["greeting_when_serving"].get("resumed") is False)

# -- a search is drawn on the receive thread ------------------------------
#
# A request thread walks the store and hands the matched records over as a
# `web.SearchJob`; the receive loop draws them into the cells a live row has,
# writes the sentence under the table and puts the answer on the job's reply.
# What a row looks like is decided there and nowhere else, which the n key
# below is what shows.


def reply_of(job):
    """The answer the receive loop left on a job, or None for none."""
    try:
        return job.reply.get_nowait()
    except queue.Empty:
        return None


def flow_rows(answer):
    return [row for row in (answer or {}).get("rows", []) if "cells" in row]


def cells_of(answer):
    return [row["cells"] for row in flow_rows(answer)]


def found(records, position=None, exhausted=True, timed_out=False):
    return Result(records, position, exhausted, timed_out)


check("a run with the store off is given nothing to search",
      run([], [doc_packet(0)], argv=["--flow-store", "off"])["site"].searches
      is None)
default_run = run([], [doc_packet(0)])
check("a run naming no store still hands the server the store it writes",
      default_run["site"].searches is not None
      and default_run["site"].store_path == main.store.default_path(),
      ascii(default_run["site"].store_path))
check("with the columns a search answer carries",
      default_run["site"].columns == web_columns(),
      ascii(default_run["site"].columns))

search_dir = tempfile.mkdtemp(prefix="nettail-search-")
search_store = os.path.join(search_dir, "flows.sqlite3")
hosts_file = os.path.join(search_dir, "hosts")
with open(hosts_file, "w", encoding="utf-8") as handle:
    handle.write("192.0.2.10 printer.example\n")
named_argv = ["--flow-store", search_store, "--hosts", hosts_file]

live = run([], [doc_packet(0), doc_packet(2)], argv=named_argv)
live_cells = [f["cells"] for f in live["flows"]]
check("the run to be searched published four flows", len(live_cells) == 4,
      str(len(live_cells)))
check("and handed the server the store it wrote them to",
      live["site"].store_path == search_store, ascii(live["site"].store_path))

oldest = web.SearchAsk(Query(None, None, None, 0.0, 9e12, False), None, 0,
                       None, None, None)
newest = oldest._replace(query=oldest.query._replace(newest=True))
oldest_found = search.run(search_store, oldest.query)
newest_found = search.run(search_store, newest.query)
check("the store holds those four, every one",
      len(oldest_found.records) == 4 and oldest_found.exhausted
      and len(newest_found.records) == 4, ascii(oldest_found[1:]))

# Between the two packets a search is drawn, and the n key is pressed before
# a third. Each job is put on at one poll and drawn on the next turn.
oldest_job = web.SearchJob(oldest, oldest_found)
newest_job = web.SearchJob(newest, newest_found)
named_job = web.SearchJob(newest, newest_found)
drawn = run([(3, "n", None)], [doc_packet(4), doc_packet(6)],
            argv=named_argv,
            searches=[(1, oldest_job), (2, newest_job), (4, named_job)])
answer = reply_of(oldest_job)
newest_cells = cells_of(reply_of(newest_job))
named_cells = cells_of(reply_of(named_job))
check("a search is answered", answer is not None, ascii(answer))
check("with the same cells the live rows had, oldest first",
      cells_of(answer) == live_cells,
      ascii((cells_of(answer), live_cells)))
check("and newest first, the other way round",
      list(reversed(newest_cells)) == live_cells, ascii(newest_cells))
check("with the lines under each row beside its cells",
      flow_rows(answer)
      and all(row.get("extra") == [] for row in flow_rows(answer)),
      ascii(flow_rows(answer)))
check("the n key was pressed between the two searches",
      "showing names" in plain(drawn["err"]), ascii(plain(drawn["err"])[-300:]))
check("and moved what the search after it drew",
      named_cells and named_cells != newest_cells
      and plain(named_cells[-1][3]).startswith("printer:51000"),
      ascii(named_cells[-1:]))
check("a search consumes no serial: the live flows after it count on",
      [f["n"] for f in drawn["flows"]] == [1, 2, 3, 4],
      ascii([f["n"] for f in drawn["flows"]]))

# A name too long for the terminal's endpoint column and short enough for the
# browser's. A searched row is drawn at the browser's width, as the live row
# is, so the whole name is there in both rather than cut with an ellipsis in
# one of them. One label, since a name is drawn up to its first dot.
long_name = "the-office-printer-on-the-second-floor-by-the-door"
long_dir = tempfile.mkdtemp(prefix="nettail-search-wide-")
long_store = os.path.join(long_dir, "flows.sqlite3")
long_hosts = os.path.join(long_dir, "hosts")
with open(long_hosts, "w", encoding="utf-8") as handle:
    handle.write("192.0.2.10 %s\n" % long_name)
long_argv = ["--flow-store", long_store, "--hosts", long_hosts]
long_live = run([], [doc_packet(0)], argv=long_argv)
long_found = search.run(long_store, oldest.query)
wide_job = web.SearchJob(oldest, long_found)
run([], [], argv=long_argv, searches=[(1, wide_job)])
live_ends = [f["cells"][3] for f in long_live["flows"]]
searched_ends = [cells[3] for cells in cells_of(reply_of(wide_job))]
check("a searched row's endpoint cell is the live row's",
      len(live_ends) == 2 and searched_ends == live_ends,
      ascii((searched_ends, live_ends)))
check("with the whole name in it, not one cut short",
      searched_ends and long_name in plain(searched_ends[0])
      and "\u2026" not in plain(searched_ends[0])
      and len(plain(searched_ends[0]).strip()) > ENDPOINT_WIDTH,
      ascii(searched_ends[:1]))

day = search.day_of(oldest_found.records[0]["_timestamp"])
check("the first row is the day line", answer and answer["rows"][0]
      == {"day": search.day_text(day)}, ascii(answer and answer["rows"][:1]))
check("an exhausted search writes no cursor", answer and answer["cursor"] is None,
      ascii(answer and answer["cursor"]))
check("and says it found every match",
      answer and answer["summary"] == "4 flows. That is every match."
      and answer["button"] is None, ascii(answer and answer["summary"]))
check("and marks no countries on a run that asked for none",
      answer and answer["countries"] is False and answer["credit"] is None,
      ascii(answer and (answer["countries"], answer["credit"])))
check("and is nothing but the six fields",
      answer and sorted(answer) == ["button", "countries", "credit", "cursor",
                                    "rows", "summary"], ascii(answer))

# Not exhausted: a cursor to carry on from, counting on from the rows already
# shown, with the day of the last row and the bounds the first page resolved.
# Each built by hand, since four rows never fill a page.
carried = oldest._replace(query=newest.query, shown=7)
full_job = web.SearchJob(carried, found(newest_found.records,
                                        newest_found.position, False))
late_job = web.SearchJob(carried, found(newest_found.records,
                                        newest_found.position, False, True))
empty_job = web.SearchJob(oldest, found([]))
run([], [], argv=named_argv,
    searches=[(1, full_job), (2, late_job), (3, empty_job)])
full = reply_of(full_job)
last_time = plain(cells_of(full)[-1][0]).strip() if cells_of(full) else None
check("a full page writes a cursor counting on from the rows shown before",
      full and full["cursor"] == {
          "at": list(newest_found.position), "shown": 11, "day": day,
          "lo": 0.0, "hi": 9e12}, ascii(full and full["cursor"]))
check("and says how far it got by the last row's time",
      full and full["summary"] == "11 flows shown, the oldest at %s." % last_time
      and full["button"] == "Older", ascii(full and full["summary"]))
late = reply_of(late_job)
check("a search the clock stopped says how far it searched",
      late and late["summary"].startswith("11 flows so far. Searched back to")
      and late["button"] == "Keep searching" and late["cursor"] is not None,
      ascii(late))
empty = reply_of(empty_job)
check("a search that passed nothing says none match, with no cursor",
      empty == {"rows": [], "summary": "No flows match.", "button": None,
                "cursor": None, "countries": False, "credit": None},
      ascii(empty))

# With nobody on the stream at all and no datagram arriving, which is the
# ordinary state: the search page holds no stream and a live tab in the
# background has given its own up. The loop comes round on its timeout.
old_v5_job = web.SearchJob(newest, found([dict(OLD_V5)], Position(T, 1)))
same_day_job = web.SearchJob(newest._replace(day=search.day_of(T - 45)),
                             found([dict(OLD_V5)], Position(T, 1)))
abandoned_job = web.SearchJob(newest, found([dict(OLD_V5)], Position(T, 1)))
abandoned_job.abandoned.set()
# A record from an older release, with no `_timestamp` and no `src_host`, and
# one whose destination address and ports are null.
now = time.time()
BARE = {"_exporter": "192.0.2.254", "_version": 5, "_export_time": int(now),
        "_uptime": 46000, "_received": now, "first_switched": 1000,
        "last_switched": 2000, "src_addr": "192.0.2.7",
        "dst_addr": "198.51.100.9", "src_port": 51000, "dst_port": 443,
        "proto": 6, "octets": 1500, "packets": 12}
NULLS = dict(OLD_V5, dst_addr=None, src_port=None, dst_port=None)
# A list where the protocol number goes is what makes `row_cells` raise:
# the protocol is looked up in a dict and a list cannot be a key.
BROKEN = dict(OLD_V5, proto=[6])
bare_job = web.SearchJob(newest, found([BARE, NULLS], Position(now, 2)))
broken_job = web.SearchJob(newest, found([dict(OLD_V5), BROKEN],
                                         Position(T, 2)))
after_job = web.SearchJob(newest, found([dict(OLD_V5)], Position(T, 1)))
# A flow whose own time is a day before its datagram left and arrived. Its row
# goes under the day its TIME cell prints, never the day it arrived.
LONG = dict(OLD_V5, _timestamp=T - 86400)
long_job = web.SearchJob(newest, found([LONG], Position(T, 1)))
# The same record searched again, which a reader paging or a watcher given a
# --web-readonly URL can do as often as they like.
broken_again_job = web.SearchJob(newest, found([BROKEN], Position(T, 1)))
unwatched = run([], [], watching=False,
                searches=[(1, old_v5_job), (2, same_day_job),
                          (3, abandoned_job), (4, bare_job), (5, broken_job),
                          (6, after_job), (7, long_job),
                          (8, broken_again_job)])
check("nobody was on the stream while the searches waited",
      unwatched.get("watched_while_searching") is False,
      ascii(unwatched.get("watched_while_searching")))
old_v5 = reply_of(old_v5_job)
check("a search is answered with nobody watching and nothing arriving",
      old_v5 is not None and old_v5.get("rows"), ascii(old_v5))
old_rows = flow_rows(old_v5)
first = plain(old_rows[0]["cells"][0]) if old_rows else ""
check("a searched row shows the time stored with it",
      first.startswith(datetime.fromtimestamp(T - 45).strftime("%H:%M:%S")),
      ascii(first))
check("and not the time its datagram was exported",
      not first.startswith(datetime.fromtimestamp(T).strftime("%H:%M:%S")),
      ascii(first))
check("under a day line for the day that time is in",
      old_v5 and old_v5["rows"][0]
      == {"day": search.day_text(search.day_of(T - 45))},
      ascii(old_v5 and old_v5["rows"][:1]))
same_day = reply_of(same_day_job)
long_answer = reply_of(long_job)
check("a row goes under the day its time is in, not the day it arrived",
      long_answer and long_answer["rows"][0]
      == {"day": search.day_text(search.day_of(T - 86400))},
      ascii(long_answer and long_answer["rows"][:1]))
check("and a continue from that same day writes no day line again",
      same_day and same_day["rows"] and "cells" in same_day["rows"][0]
      and not any("day" in row for row in same_day["rows"]),
      ascii(same_day and same_day["rows"]))
check("a search given up on is skipped, with no answer",
      reply_of(abandoned_job) is None)
bare = reply_of(bare_job)
bare_rows = flow_rows(bare)
check("a record from an older release is drawn",
      bare and "error" not in bare and len(bare_rows) == 2, ascii(bare))
check("with the time worked out again from its header",
      bare_rows and plain(bare_rows[0]["cells"][0]).startswith(
          datetime.fromtimestamp(int(now) - 45).strftime("%H:%M:%S")),
      ascii(bare_rows[:1]))
check("and the address alone where it kept no name",
      bare_rows and plain(bare_rows[0]["cells"][3]).strip()
      == "192.0.2.7:51000", ascii(bare_rows[:1]))
check("and a dash for an end it has no address for",
      len(bare_rows) == 2 and plain(bare_rows[1]["cells"][5]).strip() == "-",
      ascii(bare_rows[1:]))
check("a record that will not draw is answered with the failure",
      reply_of(broken_job) == {"error": web.SEARCH_UNREADABLE})
check("and said on the terminal", "could not be drawn" in plain(unwatched["err"]),
      ascii(plain(unwatched["err"])[-300:]))
check("a second search over it is answered with the failure too",
      reply_of(broken_again_job) == {"error": web.SEARCH_UNREADABLE})
check("but the terminal is told once a run, not once a search",
      plain(unwatched["err"]).count("could not be drawn") == 1,
      ascii(plain(unwatched["err"])[-600:]))
check("and the loop carries on, answering the search after it",
      flow_rows(reply_of(after_job)) != [])

# Pause holds the live rows and not a search: the search page has no live
# rows to hold, and a reader who paused a tab is still owed an answer. The
# key lands before the second datagram, so its flows are the ones held.
paused_job = web.SearchJob(newest, found([dict(OLD_V5)], Position(T, 1)))
paused = run([(1, " ", None)], [doc_packet(0), doc_packet(2)],
             searches=[(3, paused_job)])
check("the run was paused, holding the second datagram's flows",
      "paused, flows are being held" in plain(paused["err"])
      and len(paused["flows"]) == 2, ascii(len(paused["flows"])))
check("and a search while paused is still answered",
      flow_rows(reply_of(paused_job)) != [])

# A name comes from the record and never from the resolver, which this run
# answers with a different name for every address and counts the asking of.
asked_about = []


class Asking(Resolver):
    def lookup(self, addr):
        asked_about.append(addr)
        return "now.example"


kept = dict(OLD_V5, src_addr="203.0.113.50", dst_addr="198.51.100.77",
            src_host="kept.example")
kept_job = web.SearchJob(newest, found([kept], Position(T, 1)))
run([], [doc_packet(0)], searches=[(1, kept_job)], resolver_class=Asking)
kept_rows = flow_rows(reply_of(kept_job))
check("a searched row draws the name its record kept",
      kept_rows and "kept.example" in plain(kept_rows[0]["cells"][3])
      and not any("now.example" in plain(cell) for cell in kept_rows[0]["cells"]),
      ascii(kept_rows))
check("the resolver stand-in was asked about the live flows",
      "192.0.2.10" in asked_about, ascii(asked_about[:6]))
check("and not once about anything the search drew",
      "203.0.113.50" not in asked_about and "198.51.100.77" not in asked_about,
      ascii(asked_about))


# A DB-IP database is owed a credit wherever its data is shown, and a search
# shows it. The credit is decided from the database's type alone, so a file
# with a tree that answers nothing is enough; test_country has the builder
# that writes a real one.
def dbip_database():
    def encode(value):
        if isinstance(value, str):
            raw = value.encode("ascii")
            return bytes([(2 << 5) | len(raw)]) + raw
        if isinstance(value, int):
            raw = value.to_bytes(4, "big").lstrip(b"\x00")
            return bytes([(6 << 5) | len(raw)]) + raw
        out = bytes([(7 << 5) | len(value)])
        for key, item in value.items():
            out += encode(key) + encode(item)
        return out

    meta = {"node_count": 1, "record_size": 24, "ip_version": 4,
            "database_type": "DBIP-Country-Lite",
            "binary_format_major_version": 2,
            "binary_format_minor_version": 0, "build_epoch": int(time.time())}
    # One node whose two records both say there is nothing here.
    return ((1).to_bytes(3, "big") * 2 + bytes(16) + b"\xab\xcd\xefMaxMind.com"
            + encode(meta))


dbip_path = os.path.join(search_dir, "dbip-country-lite.mmdb")
with open(dbip_path, "wb") as handle:
    handle.write(dbip_database())
credit_job = web.SearchJob(newest, found([dict(OLD_V5)], Position(T, 1)))
credited = run([], [], argv=["--country", "--country-db", dbip_path],
               searches=[(1, credit_job)])
owed = reply_of(credit_job)
check("a search on a run with a DB-IP database carries its credit",
      owed and owed["credit"] == {"text": country.DBIP_CREDIT,
                                  "url": country.DBIP_HOME},
      ascii(owed and owed["credit"]) + ascii(plain(credited["err"])[-300:]))
check("and says countries are being marked",
      owed and owed["countries"] is True, ascii(owed and owed["countries"]))
after_credit = web.SearchJob(newest, found([dict(OLD_V5)], Position(T, 1)))
run([], [], searches=[(1, after_credit)])
after_credit = reply_of(after_credit)
check("and a run after it owes nobody anything",
      (after_credit or {}).get("credit", "missing") is None,
      ascii(after_credit))

check("every search handed to a run reached the receive loop's queue",
      not SEARCHES_DROPPED, "%d dropped" % len(SEARCHES_DROPPED))

finish("web keys")
