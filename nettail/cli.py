"""Argument parsing, the receive loop, and the exit summary.
"""

import argparse
import io
import json
import os
import queue
import secrets
import signal
import socket
import sqlite3
import sys
import textwrap
import time
import traceback
from collections import Counter

from lanname import MODE_DESC, Resolver
from lanname.resolver import RESOLVER_CACHE_MAX
from netflume import (
    DecodeError,
    Decoder,
    ExportGap,
    SamplingChange,
    TemplateStore,
    addr_kind,
    flow_endpoints,
    flow_timestamp,
)

from . import (
    __version__,
    config,
    country,
    detail,
    jsonout,
    search,
    services,
    session,
    store,
)
from .colour import (
    C,
    PlainStream,
    behind,
    colour_on,
    strip_colour,
    strip_payload,
)
from .display import (
    ADDED_FIELDS,
    HEADER_LINE,
    StoredNames,
    address_colour,
    extra_lines,
    filter_terms,
    proto_colour,
    render,
    row_cells,
    web_columns,
)
from .feed import Feed
from .keys import (
    KEY_CHARS,
    KEY_HELP,
    QR_KEY,
    Controls,
    Keyboard,
    web_buttons,
    web_keys,
    write_keys,
)
from .qr import window as qr_window
from .qr import write_qr
from .sizescale import (
    DEFAULT_SIZE_SCALE_MAX,
    SizeScale,
    SpanScale,
    size_scale_arg,
    size_window_arg,
)
from .statusbar import (
    REPAINT_INTERVAL,
    STATUS_ROWS,
    Rates,
    StatusBar,
    snapshot,
)
from .sticky import HEADER_ROWS, MIN_STICKY_ROWS, StickyHeader
from .tally import Tally
from .values import human_bits, human_bytes, human_clock, human_count, human_duration
from .web import (
    ASK_QUEUE_MAX,
    DEFAULT_DETAIL_REFRESH,
    DEFAULT_WEB_PORT,
    HISTORY_ROWS,
    HISTORY_SCAN,
    KEY_QUEUE_MAX,
    LOOKUP_QUEUE_MAX,
    RESTORE_MAX,
    SEARCH_QUEUE_MAX,
    SEARCH_UNREADABLE,
    WEB_ENDPOINT_WIDTH,
    WEB_TOKEN_ENV,
    WebInterface,
    detail_refresh_arg,
    in_container,
    is_loopback,
    unpad,
    web_host_arg,
    web_token_arg,
    web_url_arg,
)


def should_show(rec, args):
    if not args.external_only:
        return True
    # The same two ends the display and the summary use, so that what is hidden
    # here and what is counted as external there cannot disagree.
    src, dst = flow_endpoints(rec)
    return (bool(dst) and addr_kind(dst) == "public") or (
        bool(src) and addr_kind(src) == "public")


def flow_record(rec, hdr, resolver):
    """The dictionary `--json` prints, and the one the web feed carries.

    One builder for both, so that a parser reading stdout and a browser reading
    the stream can never come to disagree about what a flow is. The exporter and
    the version are read off the header rather than passed in, which is what
    lets a flow held during a pause be rebuilt on the way out without carrying
    either of them along in the buffer.

    Built only when something is going to read it. The display path wants none
    of this, and on a busy link assembling a dictionary per flow for nobody
    would be real work in the hot path.
    """
    out = dict(rec)
    out["_exporter"] = hdr["exporter"]
    out["_version"] = hdr["version"]
    out["_timestamp"] = flow_timestamp(rec, hdr)
    if hdr.get("ingest_id") is not None:
        out["_ingest_id"] = hdr["ingest_id"]
    # What the datagram said about itself, which nothing downstream of the
    # receive loop used to see. A flow is one record out of one export message,
    # and half the questions worth asking about it are about the message: which
    # observation domain it came from, whether anything was lost on the way,
    # what the exporter's clock said against what this machine's said, and
    # whether the figures are a sample rather than a count.
    #
    # Underscored like the three above, and named after netflume's own
    # METADATA_KEYS where there is a precedent to follow, so that a parser
    # reading this alongside a decoder sees one vocabulary. Each is written
    # only where the header has the fact: a hand-built header, or one from a
    # version that does not carry the field, says nothing rather than saying
    # null. `_uptime` is the one that is routinely absent, since IPFIX
    # replaced the exporter uptime with an absolute export time.
    for key, field in (("_domain", "domain"), ("_sequence", "sequence"),
                       ("_export_time", "unix_secs"), ("_uptime", "sys_uptime"),
                       ("_received", "received"),
                       ("_sampling_rate", "sampling_rate")):
        if hdr.get(field) is not None:
            out[key] = hdr[field]
    # Looked up by the two ends the row draws, which the store indexes and a
    # search's `StoredNames` answers by. An exporter that sends only post-NAT
    # addresses has nothing under the raw names, and asked by those, such a
    # flow was kept with no name and no country, so its searched row showed
    # addresses where its live row had shown names.
    #
    # The countries are the two letter code rather than the flag the display
    # draws. This is the half of the interface meant to be parsed, and a
    # parser wants the fact rather than a picture of it; a reader who wants
    # the flag can make one from the code and nobody can go the other way.
    # Each of the four is absent when there is nothing to say: no name, no
    # database, no country marking asked for, or an address the database had
    # no answer to. Written through `ADDED_FIELDS` so that the v key's line
    # leaves out exactly what was added here.
    src, dst = flow_endpoints(rec)
    added = (resolver.lookup(src), resolver.lookup(dst),
             country.country_of(src), country.country_of(dst))
    for key, value in zip(ADDED_FIELDS, added, strict=True):
        if value:
            out[key] = value
    return out


def _no_constant(name):
    """Refuse `NaN` and `Infinity`, which a browser's `JSON.parse` refuses."""
    raise ValueError(f"{name} is not JSON")


def stored_record(raw, ingest_id):
    """One stored row's record, decoded strictly, with its ingest id beside it.

    Strictly because `json.loads` takes `NaN` and `Infinity` and writes them
    back out again, and a browser's `JSON.parse` takes neither: a row holding
    one drew perfectly and then broke the whole event it rode in, every other
    row of that replay or scroll back with it. The collector never writes
    either, so a row that has one was damaged, and is refused here with the
    rest of that kind.
    """
    record = json.loads(raw, parse_constant=_no_constant)
    record["_ingest_id"] = ingest_id
    return record


def stored_header(record):
    """The header a stored record was drawn under, rebuilt from the record.

    `flow_record` copied what the header knew into the record's underscored
    keys, so this is that copy read back. Every row drawn out of the store
    goes through it, replayed, scrolled back to or searched for, so that the
    three cannot come to rebuild one header three ways.
    """
    return {
        "exporter": record["_exporter"],
        "version": record["_version"],
        "unix_secs": record.get("_export_time"),
        "sys_uptime": record.get("_uptime"),
        "received": record.get("_received"),
        "sampling_rate": record.get("_sampling_rate"),
        "sequence": record.get("_sequence"),
        "domain": record.get("_domain"),
    }


def country_credit():
    """The credit the loaded database is owed, as a browser is sent it.

    The words and the address apart, or None where nothing is owed. One
    function because two answers carry it, the status frame and a search,
    and the licence asks for the same credit wherever the data is shown.
    """
    owed = country.credit()
    return {"text": owed[0], "url": owed[1]} if owed else None


# Whether the browser is to be shown colour. Settled once by main() and read
# by the publish paths below, rather than threaded through a dozen callers
# that have no other interest in it. A run with no web interface settles it
# False, and the one thing that then asks, the banner kept for a greeting no
# browser will fetch, loses colour nobody would have seen.
_WEB_COLOUR = True


def for_web(text):
    """Prose on its way to the feed, with colour taken out if it was refused.

    The terminal's copy has already been dealt with by then, either at the
    source or by the stream it was written to, so this is the browser's half
    of the same question.
    """
    return text if _WEB_COLOUR else strip_colour(text)


def detail_for_web(payload):
    """A details report on its way to the feed, with the same question asked.

    `for_web` is this for a block of prose. The report is not one block but
    nested lists of finished strings, painted in `detail.py` in the vocabulary
    the rows and the summary already use, so the browser's half of the colour
    question is asked by walking it. There is no terminal half to ask: a
    console has nowhere to put a dialog, and this payload goes to the feed and
    nowhere else.
    """
    return payload if _WEB_COLOUR else strip_payload(payload)


def colour_choice(args, isatty, no_colour_env):
    """Whether the terminal and the browser each take colour.

    Two answers because there are two readers. `--colour` is the terminal's,
    and means what it always meant: `auto` gives colour to a terminal and
    withholds it from a redirected stream, where escape codes are somebody
    else's problem to strip. `NO_COLOR` is a convention about a terminal, so
    it is scoped to that one and leaves the browser alone.

    The browser's answer is `--web-colour`, on unless it is turned off,
    because a browser is a colour-capable reader whatever stdout happens to
    be. It used to be decided by `--colour`, and a detached container, which
    has no terminal by definition and is the arrangement the image exists for,
    therefore served a colourless view unless somebody knew to say
    `--colour always`.
    """
    wanted = "never" if args.no_color else args.colour
    if wanted == "always":
        terminal = True
    elif wanted == "never":
        terminal = False
    else:
        terminal = bool(isatty) and not no_colour_env
    return terminal, bool(args.web) and args.web_colour == "on"


def tee(bus, kind, render, out=None, per_reader=False):
    """Print a block of prose, and hand the same characters to the feed.

    `render` is anything that takes an `out=` and prints to it, which is nearly
    every piece of prose this program emits: the summary, the host list, the key
    listing, the decoder notices. Capturing first and then writing what was
    captured is what keeps the two views honest. A browser is shown the
    characters the terminal was shown, rather than a second rendering of the
    same facts that could drift from the first.

    With nobody watching there is nothing to capture for, so the block is
    rendered straight at the terminal and no buffer is built at all.

    One rendering serves both readers even when they want different colour,
    because neither is handed the buffer directly: a terminal that is not
    having colour is behind a stream that takes it out, and a browser that is
    not having it gets the same treatment from `for_web`. Colour is the only
    thing that differs, and taking it out of finished text is exactly as good
    as never painting it.

    `per_reader` is for the one block where that is not true. The host list
    marks a superseded name with a trailing star when there is no colour to
    dim it with, so a reader without colour is shown different words rather
    than the same words undressed, and stripping cannot put the star back.
    That block is rendered once for each reader when the two disagree. It is
    a flag rather than the rule because rendering twice means reading live
    state twice: `write_summary` alone would recompute how long the run has
    been going and ask the resolver for every top talker's name again, so the
    two copies could differ by more than colour and the second pass would
    enqueue a second round of lookups.
    """
    out = out if out is not None else sys.stderr
    if bus is None or not bus.active:
        render(out)
        return
    if per_reader and colour_on(out) != _WEB_COLOUR:
        captured = io.StringIO()
        render(captured if _WEB_COLOUR else PlainStream(captured))
        render(out)
        out.flush()
        bus.prose(kind, captured.getvalue())
        return
    buffer = io.StringIO()
    render(buffer)
    text = buffer.getvalue()
    out.write(text)
    out.flush()
    bus.prose(kind, for_web(text))


class _ProseTee:
    """A stream that writes to the terminal and publishes finished lines.

    What `Controls` answers a key with is one line printed to its `out`, and
    print() reaches a stream twice for that, once with the text and once with
    the newline. Publishing on each write would put half a line in front of a
    browser and then an empty one, so this holds what it is handed until a
    newline arrives and publishes a line at a time.

    The buffer is split whether or not anything is watching, so that a browser
    connecting mid-line is never handed the tail of a sentence it missed the
    start of, and so that nothing accumulates through a long unwatched run.
    """

    def __init__(self, bus, stream):
        self.bus = bus
        self.stream = stream
        self._pending = ""

    def write(self, text):
        self.stream.write(text)
        self._pending += text
        while "\n" in self._pending:
            line, self._pending = self._pending.split("\n", 1)
            if line and self.bus is not None and self.bus.active:
                self.bus.prose("reply", for_web(line))
        return len(text)

    def flush(self):
        self.stream.flush()

    def isatty(self):
        return self.stream.isatty()


def _painted(*pieces):
    """A cell built from (text, colour) pieces.

    Hands back the plain text alongside the coloured text, because a column is
    padded to the width a reader sees and escape codes are not seen.
    """
    pieces = [piece for piece in pieces if piece[0]]
    plain_text = "".join(text for text, _colour in pieces)
    painted = "".join(f"{colour}{text}{C.RESET}" if colour else text
                      for text, colour in pieces)
    return plain_text, painted


PAIR_ARROW = " <-> "     # between the two ends of one conversation
FLOW_ARROW = " -> "      # from a flow's source towards its destination
SUMMARY_WIDTH = 120      # how long a summary row may run with no window to ask


def _fitted(cell, width):
    """A cell padded to width, or trimmed to it saying so, text and paint both.

    Both come back because whatever goes next to the cell has to measure what
    a reader sees, and neither the escape codes nor the padding are that.
    """
    plain_text, painted = cell
    if len(plain_text) > width:
        plain_text = plain_text[:width - 3] + "..."
        return plain_text, f"{C.CYAN}{plain_text}{C.RESET}"
    pad = " " * (width - len(plain_text))
    return plain_text + pad, painted + pad


def _column(cell, width):
    """Pad a cell to width, or trim it saying so rather than let a row wrap."""
    return _fitted(cell, width)[1]


def _arrow_column(halves, arrow, width):
    """How wide the first half of an endpoint pair is drawn, for a whole table.

    Left aligned, an arrow stops wherever the address in front of it happens
    to stop, and the eye hunts for the break in every row. One width for the
    first half of every row puts the arrows in a column instead. Where the
    widest row fits as it is, that width is the widest first half and nothing
    is trimmed for it. Where it does not, the first half gets what is left
    once the widest second half has its room, and never less than half the
    line: past that the trimming has moved from one side to the other rather
    than stopped.
    """
    room = width - len(arrow[0])
    widest = max(len(plain) for (plain, _paint), _right in halves)
    facing = max(len(plain) for _left, (plain, _paint) in halves)
    if widest + facing <= room:
        return widest
    return min(widest, max(room - facing, room // 2))


def _endpoints(left, arrow, right, column):
    """Two ends of a conversation, the arrow between them starting at column."""
    text, colour = arrow
    left_plain, left_painted = _fitted(left, column)
    right_plain, right_painted = right
    return (f"{left_plain}{text}{right_plain}",
            f"{left_painted}{colour}{text}{C.RESET}{right_painted}")


class WatchedTemplates(TemplateStore):
    """A template store that remembers every template it was handed.

    netflume raises an object for a sampling rate, an export gap, a datagram
    it could not read and a template that is new or changed, but not for one
    resent unchanged. The whole fact, resends included, exists in one place,
    which is `put`, returning True for a template that is new or changed and
    False for a resend, so standing a subclass in the decoder's way is how
    this program hears about it without parsing the datagram a second time.

    netflume 0.3.0 raises a `TemplateLearned`, which is the better home this
    note used to say it was waiting for, and this has not moved onto it. The
    event fires for a template that is new or changed and deliberately not for
    one resent unchanged, and the resend line below is a thing this program
    prints, so moving means taking the event for one half and keeping a
    counter for the other. Worth doing, not done.

    A template resent unchanged is remembered too, and marked as such rather
    than dropped. Both are worth saying and they are not worth saying at the
    same length: the shape is news once, and after that the news is only that
    the exporter is still refreshing it, which is a line.

    Only `--templates` installs one, so a run that would never print a
    template does not remember one either. That is also what bounds the list:
    the receive loop drains it after every datagram whether it is going to
    report or not, and nothing accumulates between two of them.

    Draining on the datagram rather than on the reporting is the whole of that
    bound, and it was the other way round until 0.13.1. The t key turns
    reporting off without taking the store away, so a run left in that state
    went on appending a row per template per resend, for ever, and handed the
    lot over at once to whoever turned the key back on. What is held while
    nobody is reading is the shape and not the drumbeat: one entry per
    template, the resends dropped, which bounds this by the number of
    templates the store itself holds and is what a reader turning the key on
    wanted anyway.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._seen = []
        # What was learned while nobody was reporting, keyed so that an
        # exporter refreshing a template for an hour leaves one row and not
        # sixty. Latest wins, since a template that changed twice is worth
        # spelling out as it now stands rather than as it briefly was.
        self._held = {}

    def put(self, exporter, domain, tid, fields, options=False):
        fresh = super().put(exporter, domain, tid, fields, options=options)
        self._seen.append((exporter, domain, tid, fields, options, fresh))
        return fresh

    def take_templates(self, reporting=True):
        """Hand over the templates seen since the last call, and forget them.

        A list of (exporter, domain, template id, fields, is options, is new),
        in the order the datagrams put them, so that a set carrying one of
        each is reported the way the exporter wrote it. The last of the six is
        what tells a template nobody has seen before, or one whose fields have
        changed under an ID already in use, from one being refreshed.

        `reporting` is whether anybody is being shown the answer, and it is
        asked for on every call rather than left to the caller to skip,
        because the draining is what bounds the list and has to happen either
        way. A new or changed template met while it is False is held back and
        handed over ahead of the live ones when it comes true, so that turning
        the key on spells out what arrived while it was off. A resend met then
        is dropped: how often a template comes round is worth a line as it
        happens and is worth nothing counted out afterwards.
        """
        seen = self._seen
        self._seen = []
        if not reporting:
            for entry in seen:
                if entry[5]:
                    self._held[entry[:3]] = entry
            return []
        if not self._held:
            return seen
        held = list(self._held.values())
        self._held = {}
        return held + seen


def field_spec(field):
    """One field specification, as name, kind and width in one token.

    The three are what a template actually says: which information element,
    how netflume will read it, and how many bytes it takes in a record. An
    element this build has no name for arrives as `ie<id>` already, and an
    enterprise one as `e<pen>.<id>`, so an unknown field still says which it
    was. 0xFFFF is IPFIX's "the record says", which is a width no number
    could stand for.
    """
    name, kind, length = field
    return f"{name}:{kind}/{'var' if length == 0xFFFF else length}"


def report_templates(seen, out=None):
    """Spell a template out the first time it arrives, and note it after that.

    A template is the shape every later record from that exporter is read
    through, so a run that cannot make sense of what it is showing is usually
    a run where the template is the thing to look at. The fields are spelled
    out once rather than once per datagram, because exporters resend the same
    template every few minutes and a reader wants the shape, not the drumbeat.
    A template that arrives changed under an ID already in use is spelled out
    again, which is the case worth seeing most: every record behind it is now
    read differently.

    A refresh gets a line and no field list. Saying nothing at all would be
    the other reasonable answer and is the worse one, because how often a
    template comes round is itself a thing to look at: an exporter refreshing
    far more often than it needs to, or one that has stopped, shows up here
    and nowhere else. Saying it in full would drown the flows, which is what
    the two lengths are for.

    The fields are wrapped to the reader's window rather than run off the
    right of it, since a template of thirty fields is ordinary and the whole
    point is that it can be read. Colour goes on a wrapped line at a time, so
    the widths measured are the characters a reader sees.
    """
    out = out if out is not None else sys.stderr
    room = (qr_window(out)[0] or qr_window(sys.stderr)[0] or SUMMARY_WIDTH)
    for exporter, domain, tid, fields, options, fresh in seen:
        kind = "options template" if options else "template"
        if not fresh:
            print(f"{C.GREY}{exporter} (domain {domain}) resent {kind} {tid}, "
                  f"unchanged{C.RESET}", file=out)
            continue
        # A variable length field has no width until a record declares one,
        # so what the template fixes is a floor rather than a size. The floor
        # is not the fixed fields alone: every such field costs at least the
        # one byte of length prefix the record has to carry in front of it,
        # which is netflume's own rule in `record_min_length`. That is
        # repeated here rather than imported, because the name left netflume's
        # public surface in 0.2.0 and is documented as free to move, but the
        # arithmetic has to agree with it or this says a record can be shorter
        # than the decoder will ever accept.
        variable = any(length == 0xFFFF for _name, _kind, length in fields)
        size = sum(1 if length == 0xFFFF else length
                   for _name, _kind, length in fields)
        print(f"{C.BLUE}{exporter} (domain {domain}) sent {kind} {tid}: "
              f"{len(fields)} field{'' if len(fields) == 1 else 's'}, "
              f"{'at least ' if variable else ''}{size} bytes a record"
              f"{C.RESET}", file=out)
        spelled = " ".join(field_spec(field) for field in fields)
        for line in textwrap.wrap(spelled, width=max(room - 4, 20),
                                  break_long_words=False,
                                  break_on_hyphens=False):
            print(f"    {C.GREY}{line}{C.RESET}", file=out)


def report_events(events, args, out=None):
    """Say out loud what the decoder noticed while reading the wire.

    netflume raises these as objects and prints nothing itself, which is what
    a library owes its caller. Putting them on screen is this program's job,
    and the wording is about what the reader has to do rather than about what
    went past: a sampling notice exists to say the counts below are short, and
    a gap notice to say the loss happened before the decoder ever saw it.

    Undecodable datagrams are held back unless --verbose. On a port anyone can
    reach, one malformed sender would otherwise scroll the flows away.
    """
    out = out if out is not None else sys.stderr
    for event in events:
        if isinstance(event, SamplingChange):
            if event.rate == 1:
                print(f"{C.GREEN}{event.exporter} now reports no sampling. "
                      f"Counts below are complete again.{C.RESET}", file=out)
            else:
                print(f"{C.YELLOW}{event.exporter} reports 1-in-{event.rate} "
                      f"sampling. The byte and packet counts shown are a "
                      f"sample, so real traffic is roughly {event.rate}x "
                      f"higher. Turn sampling off at the exporter for true "
                      f"counts.{C.RESET}", file=out)
        elif isinstance(event, ExportGap):
            print(f"{C.RED}{event.exporter} skipped {event.missed} "
                  f"{event.unit}. Exports are being lost before they reach "
                  f"the decoder; check the network path and whether this "
                  f"collector is keeping up.{C.RESET}", file=out)
        elif isinstance(event, DecodeError) and args.verbose:
            print(f"{C.RED}{event.reason} datagram from {event.exporter}: "
                  f"{event.detail}{C.RESET}", file=out)


def write_hosts(resolver, out=None, hosts=None):
    """List the local addresses seen this session and the names they answered to.

    Everything discovered at any point, not what happens to be cached: names
    expire and the cache evicts, and the useful question hours later is still
    "what did you see". Where an address answered to more than one name the
    most recent leads and the rest follow, dimmed, or marked with a star when
    there is no colour to dim. That question is asked of the stream being
    written to rather than of the program, because a run can be showing a
    browser colour while this terminal is having none.

    `hosts` is for the caller that renders this twice, once for each reader.
    Taken here it would be read twice, and a name the resolver discovered in
    between would appear in one copy and not the other.
    """
    out = out if out is not None else sys.stderr
    hosts = resolver.local_hosts() if hosts is None else hosts
    print(f"\n{C.BOLD}{C.BLUE}Local hosts seen{C.RESET}", file=out)
    if not hosts:
        print(f"  {C.GREY}none yet{C.RESET}", file=out)
        return
    for addr, names in hosts:
        current, older = names[0], names[1:]
        shown = [f"{C.GREEN}{current}{C.RESET}"]
        for name in older:
            shown.append(f"{C.DIM}{name}{C.RESET}"
                         if colour_on(out) else f"{name}*")
        print(f"  {C.CYAN}{addr:<18}{C.RESET} {'  '.join(shown)}", file=out)
    print(f"  {C.GREY}{len(hosts)} address{'' if len(hosts) == 1 else 'es'}"
          f"{'' if colour_on(out) else ', * marks a name that has been superseded'}"
          f"{C.RESET}", file=out)


def write_summary(stats, tally, resolver, sequences, sampling, args,
                  started, out=None):
    """Print what arrived, what it was, and what it implies about the link.

    Called on the way out, and from the s key while running, which is why it
    takes what it needs as arguments rather than reaching into the loop.
    """
    out = out if out is not None else sys.stderr

    # An address column is drawn as wide as its rows need and no narrower
    # than it always was, so that a name is shown whole wherever there is
    # room for it, and trimmed only where there is not. The room is the
    # window the report is going to: `out` when that is a terminal, and
    # stderr when `out` is the buffer `tee` renders into for the browser's
    # copy, since the same characters reach stderr from there. With neither,
    # a file or a pipe, nothing wraps and SUMMARY_WIDTH is the row that is
    # long enough.
    row_width = (qr_window(out)[0] or qr_window(sys.stderr)[0]
                 or SUMMARY_WIDTH)

    def table_width(needed, default, overhead):
        """How wide an address column is drawn, for one table.

        `needed` is what the widest row asks for, `default` the width the
        column was always drawn at, and `overhead` what else is on the row
        beside it: the margin, the figures, and the gaps between.
        """
        return max(default, min(needed, row_width - overhead))

    # Gathered before anything is printed, because the colour ramp below is
    # ranged over these rows and has to see the same figures the reader will.
    protocol_rows = tally.top_protocols(8)
    service_rows = tally.top_services(8)
    pairs_by_bytes = tally.top_pairs_by_bytes()
    pairs_by_packets = tally.top_pairs_by_packets()
    longest = tally.longest_flows()
    talkers = tally.top_external(10)
    internal = tally.top_internal(10)

    # One ramp for the whole report, stretched over the figures it is about to
    # print, so a colour says how a number compares with its neighbours here.
    sizes = ([stats["bytes_rx"], tally.external_bytes, tally.inbound_bytes,
              tally.outbound_bytes]
             + [octets for _name, octets, _in, _out in protocol_rows]
             + [octets for _name, octets, _in, _out in service_rows]
             + [octets for _pair, octets in pairs_by_bytes]
             + [details[5] for _duration, details in longest]
             + [octets for _ip, octets, _in, _out in talkers]
             + [octets for _ip, octets, _in, _out in internal])
    ramp = SpanScale(sizes)

    def address(addr, port, name_at):
        """One endpoint: the address, its port, and the name it answers to.

        Three things worth telling apart at a glance, so they get three
        colours rather than one run of text. The address itself is coloured by
        what kind it is, the same distinction the flow display draws: cyan for
        somewhere out on the internet, blue for somewhere on this network.

        `name_at` is the column the name's bracket opens in, which
        `with_names` works out for a whole column of addresses at once, and
        it is the only caller: where a name goes is never one row's to say.

        A country, where one was asked for and known, is a fourth thing and
        sits where the flow display puts it: after the port and in front of
        the brackets. Grey, because it is the least of the four and because
        a terminal spelling the flag out as two letters would otherwise have
        them read as part of the address.
        """
        pieces = [(str(addr) if addr else "-", address_colour(addr))]
        if port:
            pieces.append((f":{port}", C.GREY))
        pieces.append((country.mark(addr), C.GREY))
        host = resolver.lookup(addr) if addr else None
        if host:
            gap = name_at - sum(len(text) for text, _colour in pieces)
            pieces += [(" " * gap + "(", C.GREY), (host, C.GREEN), (")", C.GREY)]
        return pieces

    def with_names(column):
        """One column of endpoints, their names starting in one place.

        Every name opens three spaces past the widest address in the column
        that has one. Addresses on one network are twelve to fifteen
        characters wide, so a name set one space in from its own address sits
        a different distance in on every row, and the eye has to find each
        one afresh. An address with no name is left out of the measure: there
        is no bracket on its row for the others to clear, and a wide stranger
        with no name would otherwise push every name in the column out past
        it for nothing. `column` is the (addr, port) of every row, and what
        comes back is a painted cell per row in the same order.
        """
        widest = max((len(str(addr) if addr else "-")
                      + (len(f":{port}") if port else 0)
                      + len(country.mark(addr))
                      for addr, port in column
                      if addr and resolver.lookup(addr)), default=0)
        return [_painted(*address(addr, port, name_at=widest + 3))
                for addr, port in column]

    def row(label, value, width=18):
        print(f"  {C.GREY}{label:<{width}}{C.RESET} {C.CYAN}{value}{C.RESET}",
              file=out)

    def size_row(label, octets, width=18):
        print(f"  {C.GREY}{label:<{width}}{C.RESET} "
              f"{ramp.paint(human_bytes(octets), octets)}", file=out)

    def heading(text):
        print(f"\n{C.BOLD}{C.BLUE}{text}{C.RESET}", file=out)

    def columns(name, *headings, widths=(9, 7, 9), name_width=16):
        """A dim header row, so the numbers under it need no unit beside them."""
        cells = "  ".join(f"{text:>{width}}"
                          for text, width in zip(headings, widths, strict=True))
        print(f"  {C.GREY}{name:<{name_width}}{cells}{C.RESET}", file=out)

    # The widest size human_bytes writes is seven characters, and the left
    # half is padded to that so the slashes fall in one column down the table.
    SIZE_WIDTH = 7

    def in_out(inbound, outbound):
        """Two sizes either side of a slash, each on the ramp for its own size.

        Padded on the plain text before the paint goes on, since an aligned
        cell is aligned by what the reader sees and not by the escape codes
        around it. The right half is the end of the row and is not padded.
        """
        left, right = human_bytes(inbound), human_bytes(outbound)
        pad = " " * (SIZE_WIDTH - len(left))
        return (f"{pad}{ramp.paint(left, inbound)}"
                f"{C.GREY}/{C.RESET}{ramp.paint(right, outbound)}")

    def address_table(title, rows):
        """The busiest addresses on one side of the network edge.

        The total is split by direction beside it. What "in" and "out" mean,
        and why they mean the same thing for both sides, is written once
        where the counters are declared, in `Tally.reset`.
        """
        heading(title)
        cells = with_names([(ip, None) for ip, _n, _i, _o in rows])
        width = table_width(max(len(plain) for plain, _paint in cells), 48,
                            overhead=2 + 1 + 10 + 2 + 2 * SIZE_WIDTH + 1)
        # Measured before the header is drawn, and the header set from the
        # same width. A name wide enough to widen the column carries every
        # figure right with it, and a heading left at the width the column
        # used to be drawn at would sit short of the numbers it names. One
        # more than the column, which is the space a row puts after it.
        columns("", "bytes", f"{'in':>{SIZE_WIDTH}}/out", widths=(10, 0),
                name_width=width + 1)
        for (_ip, nbytes, inbound, outbound), cell in zip(rows, cells, strict=True):
            print(f"  {_column(cell, width)} "
                  f"{ramp.paint(f'{human_bytes(nbytes):>10}', nbytes)}  "
                  f"{in_out(inbound, outbound)}", file=out)

    elapsed = time.time() - started
    heading("Summary")
    row("runtime", human_clock(elapsed))
    row("datagrams received", stats["packets"])
    size_row("bytes received", stats["bytes_rx"])
    row("flows decoded", stats["flows"])
    row("templates learned", stats["templates_new"])
    if stats["option_records"]:
        row("option records", stats["option_records"])
    if stats["deferred"]:
        print(f"  {C.YELLOW}data sets with no template  "
              f"{stats['deferred']}{C.RESET}", file=out)
    for key in ("malformed", "parse_errors", "unsupported_version"):
        if stats[key]:
            print(f"  {C.RED}{key:<18} {stats[key]}{C.RESET}", file=out)

    if tally.proto_bytes:
        heading("Protocols")
        columns("", "bytes", "flows", "packets",
                f"{'in':>{SIZE_WIDTH}}/out", widths=(9, 7, 9, 0))
        for name, octets, inbound, outbound in protocol_rows:
            print(f"  {proto_colour(name)}{name:<16}{C.RESET}"
                  f"{ramp.paint(f'{human_bytes(octets):>9}', octets)}  "
                  f"{C.CYAN}{human_count(tally.proto_flows[name]):>7}{C.RESET}  "
                  f"{C.CYAN}{human_count(tally.proto_packets[name]):>9}{C.RESET}  "
                  f"{in_out(inbound, outbound)}", file=out)

    if tally.service_bytes:
        heading("Services")
        columns("", "bytes", "flows", f"{'in':>{SIZE_WIDTH}}/out",
                widths=(9, 7, 0))
        for name, octets, inbound, outbound in service_rows:
            # "443/https" is a number and a convention; colour says which half
            # is which, and which half to trust.
            port, slash, named = name.partition("/")
            cell = (_painted((port, C.CYAN), (slash, C.GREY), (named, C.GREEN))
                    if slash else _painted((name, C.GREEN)))
            print(f"  {_column(cell, 16)}"
                  f"{ramp.paint(f'{human_bytes(octets):>9}', octets)}  "
                  f"{C.CYAN}{human_count(tally.service_flows[name]):>7}{C.RESET}  "
                  f"{in_out(inbound, outbound)}", file=out)

    def pair_halves(pairs):
        """Both ends of every row, built once so they can be measured once."""
        return list(zip(with_names([(pair[0], None) for pair, _figure in pairs]),
                        with_names([(pair[1], None) for pair, _figure in pairs]),
                        strict=True))

    def halves_width(halves, arrow, default, overhead):
        """The endpoint column of a two-ended table, sized to its rows.

        Measured as the widest first half plus the widest second half, and
        not as the widest row: every first half is padded out to the widest
        one so that the arrows line up, so a row whose name is on the right
        is as wide as the widest name on the left plus its own. A pair of
        flows in opposite directions, named at the local end of each, is
        exactly that shape, and measuring row by row trimmed both.
        """
        needed = (max(len(left) for (left, _lp), _right in halves)
                  + len(arrow[0])
                  + max(len(right) for _left, (right, _rp) in halves))
        return table_width(needed, default, overhead)

    if pairs_by_bytes:
        arrow = (PAIR_ARROW, C.MAGENTA)

        heading(f"Busiest {tally.top} pairs by volume")
        halves = pair_halves(pairs_by_bytes)
        width = halves_width(halves, arrow, 58, overhead=2 + 1 + 9)
        column = _arrow_column(halves, arrow, width)
        for (left, right), (_pair, octets) in zip(halves, pairs_by_bytes, strict=True):
            cell = _endpoints(left, arrow, right, column)
            print(f"  {_column(cell, width)} "
                  f"{ramp.paint(f'{human_bytes(octets):>9}', octets)}", file=out)

        heading(f"Busiest {tally.top} pairs by packets")
        halves = pair_halves(pairs_by_packets)
        width = halves_width(halves, arrow, 58, overhead=2 + 1 + 9)
        column = _arrow_column(halves, arrow, width)
        for (left, right), (_pair, packets) in zip(halves, pairs_by_packets,
                                                   strict=True):
            cell = _endpoints(left, arrow, right, column)
            print(f"  {_column(cell, width)} "
                  f"{C.CYAN}{human_count(packets):>9}{C.RESET}", file=out)

    if longest:
        arrow = (FLOW_ARROW, C.MAGENTA)
        heading(f"Longest {tally.top} flows")
        halves = list(zip(with_names([(d[0], d[1]) for _duration, d in longest]),
                          with_names([(d[2], d[3]) for _duration, d in longest]),
                          strict=True))
        width = halves_width(halves, arrow, 56, overhead=2 + 7 + 2 + 6 + 1 + 1 + 9)
        column = _arrow_column(halves, arrow, width)
        for (left, right), (duration, details) in zip(halves, longest, strict=True):
            proto_name, octets = details[4], details[5]
            cell = _endpoints(left, arrow, right, column)
            print(f"  {C.CYAN}{human_duration(duration):>7}{C.RESET}  "
                  f"{proto_colour(proto_name)}{proto_name:<6}{C.RESET} "
                  f"{_column(cell, width)} "
                  f"{ramp.paint(f'{human_bytes(octets):>9}', octets)}", file=out)

    if tally.external_flows:
        heading("External traffic")
        size_row("total", tally.external_bytes)
        size_row("inbound", tally.inbound_bytes)
        size_row("outbound", tally.outbound_bytes)
        row("flows", tally.external_flows)
        floor = tally.min_link_speed()
        if not floor:
            row("minimum link speed", "not enough timing data to say")
        else:
            row("minimum link speed", human_bits(floor))
            busiest = tally.busiest_moment()
            if busiest:
                row("concurrent demand", f"{human_bits(busiest)}  "
                                         f"if every flow sent evenly")
            if tally.events_dropped:
                print(f"  {C.GREY}that estimate covers the first "
                      f"{tally.rated_flows} timed external flows; "
                      f"{tally.events_dropped} later ones were not sampled"
                      f"{C.RESET}", file=out)

    if tally.pruned:
        print(f"  {C.GREY}{tally.pruned} rare conversations were dropped along "
              f"the way to bound memory; the busiest are unaffected{C.RESET}",
              file=out)

    if sequences.missed:
        heading("Export gaps")
        for label, missed, unit in sequences.report():
            print(f"  {C.CYAN}{label:<18}{C.RESET} "
                  f"{C.RED}{missed} {unit} never arrived{C.RESET}", file=out)
        if sequences.backwards:
            row("repeated or reordered", sequences.backwards)
        if sequences.resyncs:
            row("counter restarts", sequences.resyncs)
    elif sequences.watched():
        row("export gaps", "none")

    if sampling.rates:
        heading("Sampling")
        # A rate belongs to an observation domain, not to a box, and one
        # exporter can run several and sample them differently. The domain is
        # named only where the bare address would be ambiguous, which is the
        # same rule the export gap rows above follow.
        domains = Counter(exporter for exporter, _domain in sampling.rates)

        def by_exporter_then_domain(item):
            # A domain is a number, so it has to sort as one: as text, domain
            # 10 comes before domain 2. The middle element keeps a domain that
            # was never stated at the end rather than comparing None to an int.
            exporter, domain = item[0]
            return exporter, domain is None, domain or 0

        for key, rate in sorted(sampling.rates.items(),
                                key=by_exporter_then_domain):
            exporter, domain = key
            label = (f"{exporter} domain {domain}" if domains[exporter] > 1
                     else exporter)
            print(f"  {C.CYAN}{label:<18}{C.RESET} "
                  f"{C.YELLOW}1 in {rate}, so counts above are roughly "
                  f"{rate}x low{C.RESET}", file=out)

    rs = resolver.stats
    if args.resolve != "off":
        heading("Name resolution")
        row("names found", f"{rs['resolved']} (dns {rs['via_dns']}, "
                           f"mdns {rs['via_mdns']}, netbios {rs['via_netbios']})")
        row("unresolved", rs["missed"])
        if rs["dropped"]:
            print(f"  {C.YELLOW}lookups dropped, queue full  "
                  f"{rs['dropped']}{C.RESET}", file=out)
        if rs["evicted"]:
            row("cache evictions", f"{rs['evicted']} "
                                   f"(cache holds {RESOLVER_CACHE_MAX})")

    if talkers:
        address_table("Top external addresses by bytes", talkers)
    if internal:
        address_table("Top internal addresses by bytes", internal)


def web_bind_warning(bind, port, contained=None):
    """What to say when the web interface binds something other than loopback.

    On a host that bind is worth being loud about. It puts a live map of who
    on this network talked to whom on an address other machines can reach, over
    plain HTTP, guarded by a token that travels in the clear beside it.

    A specific address in a container is the exception, and gets its own
    line: under host networking it is one of the host's own addresses, which
    no publish guards, and that is the bind the compose file suggests for a
    proxy in a container of its own.

    In a container the same bind means something else entirely. Loopback inside
    the container's own namespace is unreachable from a published port, so the
    image asks for 0.0.0.0 every time it starts, and the alarming version of
    this line would then be printed on every single start. A reader who learns
    to skip it there skips it on a host too, which is the case it exists for.

    What the container cannot see is how the port was published, and that is
    where the exposure is really decided. So it says that instead: quietly,
    without colour, and pointing at the thing the reader can actually check.

    `contained` is for the tests. Left as None it asks the environment.
    """
    if contained is None:
        contained = in_container()
    if contained and bind not in ("0.0.0.0", "::", ""):
        # A specific address in a container is the container's own, reached
        # through a publish, or under host networking one of the host's,
        # which nothing published stands in front of. This cannot tell which,
        # so it says what the second means rather than promising the first.
        return (f"{C.YELLOW}the web interface is bound to {bind}. If that is "
                f"this container's own address, a published port reaches it "
                f"and the publish decides what is exposed. Under host "
                f"networking it is an address of the host itself and nothing "
                f"is published: anything that can reach {bind}, every other "
                f"container on the host included, can reach the view, with "
                f"only the token to stop it, over plain HTTP.{C.RESET}")
    if contained:
        return (f"the web interface is bound to {bind}, which is how a "
                f"published port reaches it from outside this container. What "
                f"that exposes is settled by the publish, which cannot be seen "
                f"from in here: -p 127.0.0.1:{port}:{port} keeps it to the "
                f"host, while -p {port}:{port} puts this network's traffic on "
                f"every interface the host has, over plain HTTP.")
    return (f"{C.YELLOW}the web interface is bound to {bind}, not to "
            f"loopback. Anyone who can reach that address and guess nothing "
            f"worse than the token can read which machines on this network "
            f"talked to which, and the hostnames behind them. This is plain "
            f"HTTP, so the token in the URL travels in the clear and so does "
            f"everything it fetches.{C.RESET}")


def web_port_note(asked, port, contained=None, public=None):
    """What to say when a request named a port this is not listening on.

    The refusal itself is right and stays as it is: a `Host` naming another
    port is not something a browser sends by itself, and the answer it gets is
    the same 404 a bad token gets so that probing tells nobody which of the
    two they got right. What was missing is that the reader at the terminal
    could not tell those two apart either, and one of them is their own
    doing.

    A published port mapped to a different number is how this is nearly always
    reached, so in a container the line says so in those terms and hands over
    the flag that fixes it. On a host the same mismatch means a tunnel or a
    proxy in front. A tunnel that forwards bytes untouched is answered by the
    same flag, but a reverse proxy is not: it connects to this port whatever
    the browser named, and what it needs is `--web-url`. A container can sit
    behind one as easily as a host can, so both lines name it, since nothing
    here can tell a proxy from either of the other two.

    `public` is the origin `--web-url` gave. A run that has one needs no
    telling to pass it, so it is told instead that the flag may not name the
    address the browser opened: the name it gave is taken with its own port
    or none, and a request naming any other port arrives here as a tunnel's
    would. `web_origin_note` drops its advice about the flag in the same case.

    `contained` is for the tests. Left as None it asks the environment.
    """
    if contained is None:
        contained = in_container()
    where = ("a published port mapped to a different number on the host"
             if contained else "a tunnel in front of this")
    opening = (f"{C.YELLOW}a request asked for port {asked} and this is "
               f"listening on {port}, so it was refused, and it was refused "
               f"with the same 404 a wrong token gets. {where.capitalize()} "
               f"is the usual reason.")
    if public is not None:
        return (f"{opening} The port in the address bar has to be the port "
                f"this was told to serve, or, through the proxy, the port in "
                f"--web-url ({public}) or none. If the browser opened this "
                f"through the proxy, --web-url does not match the address it "
                f"opened, so give --web-url that address; otherwise pass "
                f"--web-port {asked} to match, or move the other side to "
                f"{port}. Said once.{C.RESET}")
    proxy = (" Behind a reverse proxy, pass --web-url with the address the "
             "browser opens instead.")
    return (f"{opening} The port in the address bar has to be the port "
            f"this was told to serve, so pass --web-port {asked} to match, or "
            f"move the other side to {port}.{proxy} Said once.{C.RESET}")


def wire_text(text, limit=120):
    """Text a request sent, made fit to print on this terminal.

    A header is whatever whoever reached the port chose to send, decoded as
    latin-1, so it may hold an escape sequence that would move the cursor or
    retitle the window. Everything outside printable ascii is shown as a
    question mark, and the length is bounded so a header cannot fill the
    screen. It is cut to length before it is cleaned, so that a header of
    most of 64 KB costs no more to print than one of a hundred characters.
    Only a request carrying the token reaches the origin check, so only
    somebody holding the URL can make these lines appear at all, which
    includes a watcher given a --web-readonly one; `OriginReports` is what
    limits how many they can make.
    """
    if text is None:
        return "(none)"
    shown = "".join(ch if " " <= ch <= "~" else "?" for ch in text[:limit])
    if len(text) > limit:
        shown += "..."
    return shown


def web_origin_note(origin, host, candidates, route, public=None):
    """What to say the first time a page's request is refused for its `Origin`.

    The browser is told "bad origin" and nothing else, for the reason a
    refused `Host` gets the bare 404. The reader at the terminal is owed the
    rest, because the ordinary way to arrive here is a proxy in front whose
    `Host` and `Origin` disagree, and that is invisible from either end: both
    tabs of a page send the same origin, and only the one through the proxy
    is refused. So this names what was sent and what would have been taken,
    which are the two things that have to be compared to see it.

    `host` is the `Host` the origin was judged against, which is only the
    case when the view answers to any name, and None otherwise. Every value
    from the request goes through `wire_text` on its way out.

    Only the first refusal of a run is told all of this. A page behind a
    misconfigured proxy asks again on its own, a details dialog every few
    seconds, so the explanation in full every time would bury the flows it is
    printed between; later refusals get `web_origin_line`, as many as
    `OriginReports` allows, and a count for the rest.

    With `--web-url` given there is no flag to suggest, and the likeliest
    trouble left is that it is not quite the address the browser opened, a
    scheme or a port apart, so that is what the note says instead.
    """
    taken = ", ".join(wire_text(c) for c in candidates) or "none"
    line = (f"{C.YELLOW}a request from a browser page to /{wire_text(route)} "
            f"was refused with 403 because its Origin, {wire_text(origin)}, "
            f"is not one this view takes. It takes {taken}.")
    if host is not None:
        line += (f" This view answers to whatever name a request carries, so "
                 f"the origin has to name the same host and port as the "
                 f"request's own Host, which was {wire_text(host)}. Behind a "
                 f"proxy, the Host it sends and the Origin it passes on have "
                 f"to agree.")
    if public is None:
        line += (" Behind a reverse proxy, pass --web-url with the address "
                 "the browser opens.")
    else:
        line += (f" If the page was opened through the proxy, --web-url "
                 f"({public}) is not the address the browser opened: its "
                 f"scheme, name and port have to be exactly that address's.")
    return (line + f" Later refusals are reported in one line each, up to "
            f"{ORIGIN_LINES} every {ORIGIN_WINDOW:g} seconds, and the rest "
            f"are counted.{C.RESET}")


def web_origin_line(origin, route):
    """One line for a refusal after the first, which said why, while
    `OriginReports` still has lines to give in the current stretch."""
    return (f"{C.YELLOW}refused origin {wire_text(origin)} on "
            f"/{wire_text(route)} (403){C.RESET}")


# How many refusals after the first are printed one by one in a stretch of
# this many seconds. A page behind a broken proxy asks a few times a minute;
# a watcher holding a --web-readonly URL could ask a thousand times a second,
# and every one of those would otherwise be a line scrolling the flows away.
ORIGIN_LINES = 5
ORIGIN_WINDOW = 10.0


class OriginReports:
    """Puts refused origins on stderr: the first in full, then a few, then a
    count.

    Written for the receive loop, which hands over what `take_origin_notices`
    returned on every turn whether it holds anything or not, since a turn is
    also how a stretch of time ends. Every refusal is accounted for. The first
    of a run is explained by `web_origin_note`; up to `ORIGIN_LINES` after it
    in each `ORIGIN_WINDOW` get a line of their own; the rest, and any the
    server could not keep, are counted and reported in one line when the
    stretch ends, or by `flush` at the end of the run.

    `clock` is for the tests. `out` is looked up at each print when left as
    None, because `main` wraps stderr after this may have been built.
    """

    def __init__(self, public=None, clock=time.monotonic, out=None):
        self.public = public
        self.clock = clock
        self.out = out
        self.explained = False
        self.started = None
        self.shown = 0
        self.held = 0

    def _print(self, text):
        print(text, file=self.out if self.out is not None else sys.stderr)

    def report(self, refusals, unkept=0):
        now = self.clock()
        if self.started is None:
            self.started = now
        elif now - self.started >= ORIGIN_WINDOW:
            self.flush()
            self.started = now
            self.shown = 0
        for origin, host, candidates, route in refusals:
            if not self.explained:
                self.explained = True
                self._print(web_origin_note(origin, host, candidates, route,
                                            public=self.public))
            elif self.shown < ORIGIN_LINES:
                self.shown += 1
                self._print(web_origin_line(origin, route))
            else:
                self.held += 1
        self.held += unkept

    def flush(self):
        """Report the refusals counted and not shown, if there were any."""
        if self.held:
            self._print(f"{C.YELLOW}and {self.held} more refused for their "
                        f"origin, counted rather than shown one by one"
                        f"{C.RESET}")
            self.held = 0


def web_reach_note(bound_addr, hosts, contained=None):
    """What to say about reaching the view from another machine, or None.

    Under a wildcard bind the printed URL names 127.0.0.1, which is right for
    this machine and wrong for every other, and the reader has to know to
    substitute. This says so once, on the way in. A specific routable bind
    prints its own address, a name given with --web-host or the address given
    with --web-url is what the URL carries, and a loopback bind is reachable
    from nowhere else, so none of those needs it.

    Nor does a container, where the image binds 0.0.0.0 on every start and
    the printed 127.0.0.1 is exactly right through a published port. The
    container line printed beside it already says what a publish decides.
    `contained` is for the tests, as it is for `web_bind_warning`.
    """
    if contained is None:
        contained = in_container()
    if bound_addr not in ("0.0.0.0", "", "::") or hosts or contained:
        return None
    return ("From another machine, put this machine's address or name in "
            "place of 127.0.0.1.")


def at_a_terminal(stream):
    """Whether there is a person on the other end of this stream.

    Asked of stdin and stderr both before anything is put to somebody, and
    written to answer False for a stream that has been closed or replaced with
    None, which is what a windowless Python on Windows hands over.
    """
    try:
        return stream is not None and stream.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def ask_yes_no(question, stream, stdin):
    """Put a question to a person, and take anything but yes for no.

    Written out rather than handed to `input`, which puts its prompt on
    stdout. Stdout here is the flow rows, and half the runs this program has
    redirect it, so a question asked there is a question written into
    somebody's data and never seen.

    Anything that is not a plain yes is no, and so is the end of input: a
    stdin that closed under somebody who has walked away must not be read as
    consent. Ctrl-C is neither, and ends the run the way it ends any other
    command asking this: the person meant to stop, not to answer.
    """
    stream.write("%s [y/N] " % question)
    stream.flush()
    try:
        answer = stdin.readline()
    except KeyboardInterrupt:
        stream.write("\n")
        stream.flush()
        # 130 is what a shell reports for a command that took SIGINT, and
        # raising rather than returning is what keeps a traceback off the
        # screen: there is no handler for this anywhere above.
        raise SystemExit(130) from None
    except (EOFError, OSError):
        answer = ""
    if not answer.endswith("\n"):
        # Nothing typed the newline that would have moved the cursor down, so
        # the next line would otherwise start beside the question.
        stream.write("\n")
        stream.flush()
    return answer.strip().lower() in ("y", "yes")


def offer_country_db(note, stream=None, stdin=None, fetch=None, probe=None):
    """Offer to fetch a country database, and fetch one if told to.

    Hands back the line the caller is to print. That is `note` itself, the one
    `country.load` already wrote, whenever nothing was fetched: a run that
    could not ask, or asked and was told no, or tried and failed, is in the
    state it was already in, and the whole consequence is that no address is
    marked.

    Both ends have to be a terminal before anything is asked. A question
    written where nobody is reading and answered by whatever the pipe on stdin
    happened to hold is a program that downloads a file because it was run
    from cron, and this program runs from cron, from systemd and inside a
    container far more often than it runs from a keyboard.

    Nor is anything asked before the answer could be acted on. A machine with
    nowhere writable is told what it was told before, since a yes there could
    only have been followed by a refusal. Nor before db-ip.com has said there
    is a file there: `country.probe` asks, and a reader who could not be
    served is given the two pages to fetch one from instead of a question
    whose yes was never going to work.

    That probe is the one thing here that touches the network before anybody
    has agreed to anything, so it is announced on the line above it and it
    happens after both guards rather than before them. A run under systemd or
    cron or docker is not asked, and must not reach out either: the terminal
    check is what stops the second as well as the first, and it is why the
    order of this function is not an accident.

    What the offer says is as long as it is on purpose. It names the file, the
    licence, the size the server just gave, the address it comes from and the
    place it is going, because a program that reaches out to the network is a
    program that has to say so before it does, and because a reader is
    agreeing to somebody else's terms rather than only to a download.
    """
    stream = sys.stderr if stream is None else stream
    stdin = sys.stdin if stdin is None else stdin
    if not (at_a_terminal(stdin) and at_a_terminal(stream)):
        return note
    where = country.destination()
    if where is None:
        return note

    print(f"{C.YELLOW}no country database found. Looked in "
          f"{country.looked_in()}.{C.RESET}", file=stream)
    print(f"{C.GREY}asking db-ip.com whether there is one to fetch{C.RESET}",
          file=stream)
    url, size, trouble = (country.probe if probe is None else probe)()
    if url is None:
        # Nothing to offer, so nothing is asked. A reader who has just been
        # told the network is not going to help wants the two pages rather
        # than a question, and the collector runs on unmarked either way.
        return ("no address will be marked: db-ip.com could not be reached "
                "(%s). %s" % (trouble, country.find_online()))

    # What the server just said it weighs, rather than a figure written down
    # here that would be right until the file grew. The whole clause goes when
    # it named none, the destination included: "about twice that" with no size
    # in front of it is a sentence about nothing.
    weight = (f" It is {human_bytes(size)} to fetch and about twice that "
              f"unpacked, at {where}." if size else f" It is put at {where}.")
    print(f"{C.GREY}DB-IP publish a free one, IP to Country Lite, under the "
          f"{country.DBIP_LICENCE} licence.{weight} No address goes anywhere "
          f"either way: a country is read out of the file on this machine, "
          f"then and afterwards.{C.RESET}", file=stream)
    if not ask_yes_no("fetch it now?", stream, stdin):
        return "no address will be marked. " + country.by_hand()

    print(f"{C.GREY}fetching {url}{C.RESET}", file=stream)
    trouble = (country.download if fetch is None
               else fetch)(where, urls=(url,))
    if trouble:
        return ("could not fetch a country database: %s. %s"
                % (trouble, country.by_hand()))
    # The note for the file that is now there, which is None when it reads,
    # and which `main` turns into the same describe() line every other run
    # prints. The credit DB-IP's licence asks for is in that line, and this is
    # the run that owes it most: nobody chose this file by hand.
    return country.load(where)


def update_country_db(named=None, stream=None, fetch=None, when=None, ask=None):
    """Fetch a country database because somebody asked outright, and report.

    Hands back an exit status, since this is a thing to do rather than a
    display to set up: nothing else in this run depends on how it went, and a
    script that asks for a current database wants to know whether it got one.

    Nothing is asked here and nothing looks for a terminal, which is the whole
    difference between this and `offer_country_db`. That one has to get a yes
    out of somebody who may not be there, and every guard on it is about not
    mistaking an empty pipe for consent. Here the flag is the yes. A run from
    cron that types it meant it, and refusing to act on it for want of a
    keyboard would be refusing to do the only thing it was asked to do.

    The probe that guards the offer's question has no question to guard here;
    `download` tries both months by itself, which is what it was standing in
    for. It is asked one other thing instead, and only about a DB-IP file
    built before this month: whether a newer build is up yet. A file that is
    already the newest is left where it is, which is what makes this cheap to
    run at every start, as the compose file's country-db service does. See
    `country.newest`. `when` and `ask` are the clock and the probe, for the
    suite.

    What is being replaced is named before it goes. A database at the
    destination need not be DB-IP's, since anybody may put a GeoLite2 file
    there by hand, and swapping one publisher's data for another's without
    saying so is the wrong shape for a module that says this much about whose
    terms are being agreed to.
    """
    stream = sys.stderr if stream is None else stream
    where, trouble = country.update_target(named)
    if where is None:
        print(f"{C.YELLOW}{trouble}{C.RESET}", file=stream)
        return 1

    # Whose build it is and what day it was made, which between them are the
    # whole of what somebody needs to see that the right file is going. Not
    # `describe`, though it holds both: that line ends an old file's report by
    # naming the flag which would fetch a newer one, and saying so to a reader
    # who has just typed that flag is answering a question they have already
    # acted on.
    #
    # Opened to read them and closed again straight away, and the closing is
    # not tidiness. On Windows a mapped file cannot be replaced, and a replace
    # is how the download below ends.
    #
    # Asked while it is open whether it is already the newest, too, and left
    # alone when it is: a run at every start of a container would otherwise
    # fetch the same file again each time, for nothing.
    replacing = None
    current, latest = False, None
    if os.path.exists(where):
        if country.load(where) is None:
            replacing = "%s at %s%s" % (
                country.kind() or "database", where,
                ", built %s" % country.built() if country.built() else "")
            current, latest = country.newest(when, ask)
        country.close()
    if current:
        # The comma closes the clause `replacing` ends with, which always
        # names a build date here: `newest` answers yes only when there is one.
        print(f"{C.GREY}the {replacing}, is the newest DB-IP has published, "
              f"so it is left as it is{C.RESET}", file=stream)
        return 0
    if replacing is not None:
        print(f"{C.GREY}replacing the {replacing}{C.RESET}", file=stream)
    print(f"{C.GREY}DB-IP publish a free country database, IP to Country "
          f"Lite, under the {country.DBIP_LICENCE} licence. Fetching it to "
          f"{where}. No address goes anywhere either way: a country is read "
          f"out of the file on this machine, then and afterwards.{C.RESET}",
          file=stream)

    # Straight to the newest build when the question above found it, rather
    # than asking for this month's first and being told 404 a second time.
    urls = (latest,) if latest else None
    if fetch is None:
        trouble = country.download(where, when=when, urls=urls)
    else:
        trouble = fetch(where, urls=urls)
    if trouble:
        print(f"{C.YELLOW}could not fetch a country database: {trouble}. "
              f"{country.find_online()}{C.RESET}", file=stream)
        return 1
    # Opened before this says it worked. `download` has already opened it once
    # to decide whether to put it in place at all, and this is the same file
    # being read the way every later run will read it, which is the only thing
    # that makes the line below a report rather than a hope. The credit DB-IP's
    # licence asks for rides along in it.
    note = country.load(where)
    if note:
        print(f"{C.YELLOW}{note}{C.RESET}", file=stream)
        return 1
    print(f"{C.GREY}{country.describe()}{C.RESET}", file=stream)
    return 0


def build_parser():
    """The command line, as a parser, built here rather than inside `main`.

    Pulled out so that the set of options this program accepts can be asked
    about without running it. `scripts/install.sh` assembles a command line
    for a program it does not import, out of choices it writes down a second
    time, and the two drifted once already: the installer offered a resolver
    mode that did not exist and a default install wrote a unit the collector
    refused to start, which survived from 0.2.1 to 0.5.0 because nothing
    compared them.

    Asking the program instead is what `test_installer` does with this. It
    has to be the parser rather than `--help`, because argparse reports an
    unknown argument only once it has finished parsing, and `--help` exits
    before that: `nettail --nonsense --help` succeeds, while the invalid
    choice that actually shipped does not.
    """
    # Named rather than taken from argv[0], which is the console script's full
    # path when installed and "__main__.py" under `python -m`. Neither is what
    # anyone types, and the usage line is quoted in the README.
    #
    # Python 3.14 gave argparse a colour scheme of its own, over the usage
    # line and the options beneath it, in the help and in the usage printed
    # above an error alike. It is chosen while parsing, which is before
    # --no-color has been read and so out of reach of the switch further down:
    # `nettail --no-color --help` came out in colour regardless, and so did a
    # plain `--help` at a terminal. What colour this program prints is settled
    # in one place, so argparse is asked to keep out of it. The keyword does
    # not exist before 3.14, hence the gate.
    plain_help = {"color": False} if sys.version_info >= (3, 14) else {}
    ap = argparse.ArgumentParser(
        prog="nettail",
        description="Listen for NetFlow v5/v9/IPFIX and print flows to the console.",
        **plain_help)
    ap.add_argument("--version", action="version",
                    version=f"nettail {__version__}",
                    help="print the version and exit")
    # A file's settings and a way to write one. Mutually exclusive because
    # they are opposite directions through the same door: one says which file
    # to read, the other where to write what this run would have used, and a
    # command line asking for both is a command line that has not decided.
    conf = ap.add_mutually_exclusive_group()
    conf.add_argument("--config", metavar="FILE", default=None,
                      help="read settings from this file instead of looking "
                           "for one. Anything below can be set in it, under "
                           "the same name without its leading dashes, and "
                           "anything typed here still wins")
    conf.add_argument("--save-config", nargs="?", metavar="FILE",
                      const=config.default_save_path(), default=None,
                      help="write what this run would have used to FILE, or "
                           "to %s, and exit without collecting anything"
                           % config.default_save_path())
    ap.add_argument("--bind", default="0.0.0.0",
                    help="address to bind (default 0.0.0.0)")
    ap.add_argument("--port", type=int, default=2055,
                    help="UDP port (default 2055; 0 picks a free one, which "
                         "the startup line names)")
    ap.add_argument("--external-only", action="store_true",
                    help="only show flows involving a public IP")
    # The n and p keys, asked for at the start rather than pressed. Every
    # other key that turns part of the display on has a flag beside it, and
    # these two did not, which left two settings that a config file could not
    # say either, since a file can say what the command line can and nothing
    # more. The dest is the name the key already used, so the keys, the
    # display and a file are all talking about the same attribute.
    ap.add_argument("--names", dest="named_hosts", action="store_true",
                    help="show a host by its name in place of its address, "
                         "where a name is known. The n key turns it off and "
                         "on while running")
    ap.add_argument("--macs", dest="show_macs", action="store_true",
                    help="show hardware addresses on a line under each flow, "
                         "on the exporters that send them. The p key turns it "
                         "off and on while running")
    ap.add_argument("--verbose", action="store_true",
                    help="print every decoded field under each flow, and "
                         "report datagrams that could not be decoded. The v "
                         "key turns it off and on while running")
    ap.add_argument("--templates", action="store_true",
                    help="spell out each template the first time an exporter "
                         "sends it, and note each time one is sent again. v9 "
                         "and IPFIX only; v5 carries no templates. The t key "
                         "turns it off and on while running")
    ap.add_argument("--json", nargs="?", const=jsonout.STDOUT,
                    type=jsonout.dest_arg, metavar="FILE",
                    help="emit one JSON object per flow. On its own, or given "
                         "-, the objects go to stdout in place of the table, "
                         "as they always have. Given a path they are appended "
                         "to that file instead and the table, the keys and "
                         "the browser view carry on as if the flag were not "
                         "there")
    ap.add_argument("--flow-store", nargs="?", const=store.default_path(),
                    type=store.store_arg, metavar="FILE",
                    default=store.default_path(),
                    help="where to keep the local SQLite history of shown "
                         "flows, which the browser view scrolls back into, "
                         "searches and replays a returning tab from. On by "
                         "default, writing to %s; given a path, writes there "
                         "instead, and %s keeps no history at all"
                         % (store.default_path(), store.OFF))
    ap.add_argument("--flow-retention-days", type=store.retention_arg,
                    default=14, metavar="DAYS",
                    help="how many days of flow history to keep in the SQLite "
                         "store (default 14)")
    ap.add_argument("--flow-prune-every", type=store.cadence_arg,
                    default=store.DEFAULT_PRUNE_CADENCE, metavar="SECONDS",
                    help="how often the flow history store prunes old rows "
                         "(default 43200, which is 12 hours)")
    ap.add_argument("--flow-commit-every", type=store.cadence_arg,
                    default=store.DEFAULT_COMMIT_CADENCE, metavar="SECONDS",
                    help="how often buffered flow history writes are committed "
                         "(default 1)")
    ap.add_argument("--resume", action="store_true",
                    help="keep the session in the flow history store and pick "
                         "it up at the next start: the statistics, the "
                         "templates exporters have sent, what the keys have "
                         "set and the flows a browser can click on, so that a "
                         "restarted collector carries on where it stopped and "
                         "a browser left open reconnects to the same view. "
                         "Needs the store, and a run with a store and "
                         "without this lets a saved session go. A browser's "
                         "URL only survives a restart if the token does, so "
                         "give --web-token or %s as well" % WEB_TOKEN_ENV)
    ap.add_argument("--resume-every", type=store.cadence_arg,
                    default=session.SAVE_EVERY, metavar="SECONDS",
                    help="how often --resume saves the session while running, "
                         "at least (default 60). A clean stop saves on the way "
                         "out, so this is only what a crash or a hard kill "
                         "can lose. A save pauses the collector for as long "
                         "as it takes, which grows with the tables, so one "
                         "that took long puts the next further off")
    ap.add_argument("--colour", "--color", choices=("auto", "always", "never"),
                    default="auto", metavar="WHEN",
                    help="when to use ANSI colour on this terminal: auto (a "
                         "terminal gets it, a redirected stream does not), "
                         "always, or never. The browser view has its own "
                         "switch and is not decided by this one")
    ap.add_argument("--no-color", action="store_true",
                    help="the same as --colour never")
    ap.add_argument("--header-every", type=int, default=40,
                    help="reprint the column header every N lines "
                         "(default 40, 0 to disable)")
    ap.add_argument("--sticky-header", action="store_true",
                    help="pin the column header to the top of the window "
                         "(needs a terminal; costs scrollback)")
    ap.add_argument("--hide-status", action="store_true",
                    help="turn off the two-line status bar at the foot of the "
                         "window, which is shown by default on a terminal")
    ap.add_argument("--no-supplemental-services", action="store_true",
                    help="name ports from the system services database alone, "
                         "ignoring the list shipped with this program")

    web_grp = ap.add_argument_group(
        "web interface",
        "Off unless asked for. Serves the same flows, notices and summary to a "
        "browser over plain HTTP on the loopback address, reachable only "
        "through a random token printed at startup.")
    web_grp.add_argument("--web", action="store_true",
                         help="serve the display to a browser as well as to "
                              "this terminal")
    web_grp.add_argument("--web-port", type=int, default=DEFAULT_WEB_PORT,
                         metavar="PORT",
                         help=f"port for the web interface (default "
                              f"{DEFAULT_WEB_PORT}; 0 picks a free one, which "
                              f"the printed URL names unless --web-url gave "
                              f"it)")
    web_grp.add_argument("--web-bind", default="127.0.0.1", metavar="ADDR",
                         help="address for the web interface (default "
                              "127.0.0.1, and anything else exposes this "
                              "network's traffic over cleartext HTTP)")
    web_grp.add_argument("--web-host", type=web_host_arg, action="append",
                         default=[], metavar="NAME",
                         help="a name the view answers to. Under the loopback "
                              "default it is added beside localhost; under "
                              "another --web-bind, which otherwise answers to "
                              "any name, it restricts the view to the names "
                              "given. May be repeated")
    web_grp.add_argument("--web-url", type=web_url_arg, default=None,
                         metavar="URL",
                         help="the address a browser opens when a reverse "
                              "proxy stands in front of the view, such as "
                              "https://flows.example.com. The view answers to "
                              "that name with no port or with the URL's own "
                              "and takes the page's requests (key presses, "
                              "row clicks, filters, scrolling back and "
                              "searches) from that origin, the printed URL "
                              "becomes it, and the name narrows the view as "
                              "--web-host does. The proxy serves the view "
                              "from the root of that name")
    web_grp.add_argument("--web-token", type=web_token_arg, default=None,
                         metavar="TOKEN",
                         help="use this token in the URL instead of a fresh "
                              "random one, so that a bookmark survives a "
                              "restart. Taken from %s in the environment when "
                              "the flag is not given, which is how the "
                              "installed service receives it without it "
                              "appearing in ps" % WEB_TOKEN_ENV)
    web_grp.add_argument("--web-colour", "--web-color", choices=("on", "off"),
                         default="on", metavar="WHEN",
                         help="colour in the browser view (default on). A "
                              "browser is a colour-capable reader whatever "
                              "stdout is, so a redirected run does not take "
                              "the colour out of it")
    web_grp.add_argument("--web-readonly", action="store_true",
                         help="serve the display but accept no keys from the "
                              "browser")
    web_grp.add_argument("--web-detail-refresh", type=detail_refresh_arg,
                         default=DEFAULT_DETAIL_REFRESH, metavar="SECONDS",
                         help="how often the flow details dialog asks the "
                              "collector for its figures again (default "
                              "%g, and 0 to leave them still until Refresh "
                              "is pressed)" % DEFAULT_DETAIL_REFRESH)

    size_grp = ap.add_argument_group("flow size colour")
    size_ex = size_grp.add_mutually_exclusive_group()
    size_ex.add_argument("--size-scale-max", type=size_scale_arg, default=None,
                         metavar="BYTES",
                         help="top of the byte colour scale, K/M/G/T suffixes "
                              "accepted (default 100K)")
    size_ex.add_argument("--size-scale-dynamic", action="store_true",
                         help="re-range the colour scale to the largest flow "
                              "seen so far instead of a fixed top")
    size_grp.add_argument("--size-scale-window", type=size_window_arg, default=0,
                          metavar="FLOWS",
                          help="scope the dynamic scale to the last N flows "
                               "rather than the whole run. Implies "
                               "--size-scale-dynamic")

    country_grp = ap.add_argument_group(
        "country marking",
        "Off unless asked for. Marks every public address with the country a "
        "database says it is in, in the flow rows, the summary and the status "
        "bar alike. No country data ships with this program: point it at a "
        "MaxMind format file, which is what both of the free databases are "
        "distributed as. A run at a terminal that finds none offers to fetch "
        "DB-IP's free one, and fetches nothing without being told to. "
        "--update-country-db asks for that same file outright, whether there "
        "is a database already or not and whether there is a terminal or not.")
    country_grp.add_argument("--country", action="store_true",
                             help="mark public addresses with their country. "
                                  "Implied by --country-db")
    country_grp.add_argument("--country-db", default=None, metavar="FILE",
                             help="the database to read. Without it the "
                                  "usual places for this platform are "
                                  "searched, %s among them, and a run that "
                                  "finds none says where it looked and, at a "
                                  "terminal, offers to fetch one"
                                  % (country.search_paths()
                                     or country.UNIX_PATHS)[0])
    country_grp.add_argument("--update-country-db", action="store_true",
                             help="fetch DB-IP's free country database, put "
                                  "it where the next run will read it, and "
                                  "exit without collecting anything. Replaces "
                                  "the database that is there, or fetches a "
                                  "first one where there is none, and leaves "
                                  "a DB-IP file alone when it is already the "
                                  "newest build. With "
                                  "--country-db it refreshes that file "
                                  "instead of searching")
    # The choices are shown rather than hidden behind a metavar, which is the
    # opposite of what --colour does two groups up. WHEN is borrowed from every
    # GNU tool that has a --color, and a reader who has never seen this program
    # can still guess what goes after it. HOW is this program's own word and
    # nothing follows from it: flag and code are not a list anybody would
    # arrive at unaided. --resolve is spelled out for the same reason.
    country_grp.add_argument("--country-style", choices=("auto", "flag", "code"),
                             default="auto",
                             help="how this terminal is shown a country: flag "
                                  "for the emoji, code for the two letters, "
                                  "auto (default) for the letters where a flag "
                                  "is known not to be drawn. The browser view "
                                  "is sent the flag whatever this says, and "
                                  "draws it or not by its own fonts")

    grp = ap.add_argument_group("hostname resolution")
    grp.add_argument("--resolve", choices=Resolver.MODES, default="all",
                     help="off: static entries only, nothing looked up. "
                          "dns: reverse DNS only, fully passive. "
                          "all: reverse DNS then mDNS then NetBIOS probes (default)")
    grp.add_argument("--hosts", action="append", default=[], metavar="FILE",
                     help="static name mappings in /etc/hosts format, repeatable. "
                          "Checked before any network lookup")
    grp.add_argument("--resolve-public", action="store_true",
                     help="also reverse-resolve public addresses (PTR only)")
    grp.add_argument("--fqdn", action="store_true",
                     help="show the full name instead of just the first label")
    grp.add_argument("--resolve-workers", type=int, default=4,
                     help="background lookup threads (default 4)")
    grp.add_argument("--resolve-timeout", type=float, default=1.0,
                     help="seconds for the mDNS and NetBIOS probes together, "
                          "mDNS taking at most half (default 1.0)")
    return ap


def main():
    ap = build_parser()

    # A config file, read before the command line is parsed rather than merged
    # after it, because that ordering is what makes the command line win: what
    # a file says becomes the parser's default, and anything typed overrides a
    # default. Merged afterwards it could only have been the other way round,
    # since by then argparse cannot tell a value that was typed from a default
    # that happens to equal it.
    #
    # The baseline is what the options held before any of that, and is kept
    # for --save-config: once a file's settings are the parser's defaults, a
    # value that came from the file is indistinguishable from one nobody ever
    # chose, and saving would write the file back out without them.
    baseline = config.defaults(ap)
    settings, config_path, config_notes = config.settings(ap)
    if settings:
        ap.set_defaults(**settings)
    args = ap.parse_args()

    # A file the reader named and this could not read is an error, where one
    # found by searching is a complaint. The difference is that somebody typed
    # this one: a unit file with a typo in the path would otherwise run on
    # stock defaults for ever while saying nothing was wrong.
    if args.config is not None and config_path is None:
        ap.error(config_notes[0] if config_notes
                 else "could not read %s" % args.config)

    # And a file that sets two options the command line would refuse together.
    # argparse enforces a mutually exclusive group against what it was typed,
    # so two of them arriving as defaults walk straight through it. Said here
    # the way argparse would have said it, because a file that contradicts
    # itself has said what it wanted no more clearly than a command line that
    # does.
    for said in config.conflicts(ap, settings):
        ap.error("%s: %s" % (config_path or "the settings file", said))

    # And the other way that pair can arrive: the file set one of them and the
    # command line typed the other. argparse saw one option and refused
    # nothing, so both are set by now, and the file has beaten the command
    # line at the one thing the ordering above exists to prevent. The file's
    # side goes back to what it held before the file was read.
    for dest, value in config.overruled(ap, args, settings, baseline).items():
        setattr(args, dest, value)

    # Whether stdout is the thing carrying the records, which is what every
    # guard below is asking and is not the same question as whether records
    # are being written at all. Settled once, here, because the arguments are
    # final at this line and every reader of it wants the same answer. The
    # keys ask `jsonout.to_stdout` of `args` for themselves, holding nothing
    # else to ask it of.
    json_stdout = jsonout.to_stdout(args)

    # The token, when the flag did not carry it. This is how the installed
    # service gets one: systemd reads `EnvironmentFile` and compose reads
    # `env_file`, so by the time this runs the value is already here, and
    # nothing has to put it on a command line where `ps` would show it.
    #
    # Read here rather than as the flag's `default` so that a bad one is
    # reported against the thing that actually carried it. Somebody whose env
    # file holds a token with a slash in it is not helped by being told that
    # `--web-token` is wrong when they never typed it.
    #
    # An empty value counts as absent rather than as an error. It is what an
    # exported-but-unset variable looks like, and the answer to it is the same
    # as to no variable at all: generate one.
    if args.web_token is None:
        carried = os.environ.get(WEB_TOKEN_ENV, "").strip()
        if carried:
            try:
                args.web_token = web_token_arg(carried)
            except argparse.ArgumentTypeError as exc:
                ap.error("%s in the environment cannot be used: %s"
                         % (WEB_TOKEN_ENV, exc))

    # Checked here rather than after the socket is up, so that a bind failure
    # does not report first. This pair is ours to check because it cannot be a
    # mutually exclusive group: --size-scale-window rules out
    # --size-scale-max and not --size-scale-dynamic, which it implies, and a
    # group excludes in every direction at once.
    #
    # What reaches this is only ever a pair that came from one place, since
    # `overruled` has already settled the case where one side was typed and
    # the other came from the file. Two typed, or two out of one file, is a
    # reader who has asked for both and is told so.
    if args.size_scale_window and args.size_scale_max is not None:
        ap.error("--size-scale-window scopes the dynamic scale and cannot be "
                 "combined with --size-scale-max")

    # And the two options that are things to do instead of collecting, which
    # for that reason cannot both be done. Ours to check rather than a
    # mutually exclusive group because --save-config is already in one, with
    # --config, and argparse allows an option only one group. Widening that
    # group is not the answer either: reading settings from a file while
    # fetching a database contradicts nothing, and refusing it would refuse a
    # command line there is nothing wrong with.
    if args.save_config is not None and args.update_country_db:
        ap.error("--save-config and --update-country-db are both done instead "
                 "of collecting, so only one of them can be asked for")


    scale = SizeScale(
        top=DEFAULT_SIZE_SCALE_MAX if args.size_scale_max is None
        else args.size_scale_max,
        # Asking for a window is asking for a dynamic scale.
        dynamic=args.size_scale_dynamic or bool(args.size_scale_window),
        window=args.size_scale_window,
    )

    # The display reaches for a few characters that are not in every console
    # code page: the arrows between the endpoints, the ellipsis a trimmed name
    # ends in. Redirected into a file on Windows stdout comes up as cp1252,
    # where printing one of those raises instead of printing it, and the
    # collector would die on its first flow rather than on anything to do with
    # the network. Ask for UTF-8, and settle for replacing what still cannot be
    # encoded over stopping.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass

    # Colour, for each of the two readers there are. This has to come after
    # the reconfigure above, which wants the real streams, and after nothing
    # else: it reads stdout to find out whether it is a terminal, and then may
    # replace both streams with wrappers that take the colour back out.
    #
    # `--colour` is the terminal's switch and means what it always meant.
    # `--web-colour` is the browser's, on by default, because a browser is a
    # colour-capable reader however stdout was set up. One switch for both is
    # what this replaces, and the arrangement it got wrong was the one the
    # container image exists for: a detached container has no terminal, so
    # `auto` blanked the codes for the whole process and the browser view,
    # which is the only thing that image is for, came out white.
    global _WEB_COLOUR
    terminal_colour, _WEB_COLOUR = colour_choice(
        args, sys.stdout.isatty(), os.environ.get("NO_COLOR"))

    if not terminal_colour and not _WEB_COLOUR:
        # Nobody wants it, so nothing is painted in the first place. This is
        # the whole of what a run without --web does, which is what keeps such
        # a run exactly as it was.
        C.disable()
    elif not terminal_colour:
        # The browser is having colour and this terminal is not, so it is
        # painted at the source and taken out on the way here. Only the colour
        # comes out: the sticky header and the status bar write their margins,
        # their cursor moves and their erases to this same stream, and those
        # go through untouched.
        # Guarded so that wrapping is idempotent. Nothing calls main() twice
        # in one process today except a test, and a stream wrapped twice
        # would work while saying, to anything that looked, that it had
        # already been dealt with.
        if not behind(sys.stderr, PlainStream):
            sys.stderr = PlainStream(sys.stderr)
        if not json_stdout and not behind(sys.stdout, PlainStream):
            # With the records on stdout it carries json.dumps output, which
            # has never had a colour code in it, so there is nothing to take
            # out and no reason to put a substitution in front of every flow.
            # A run writing them to a file has the table on stdout as usual
            # and is wrapped as usual.
            sys.stdout = PlainStream(sys.stdout)

    # Which file the settings came from, said out loud every time. A config
    # file in the working directory is a file somebody else may have put
    # there, and a run that quietly took its options from one would be worse
    # than not having the feature at all. Printed here rather than where it
    # was read, because the colour above has only just been settled and this
    # is the first line anything prints.
    if config_path is not None:
        print(f"{C.GREY}settings from {config_path}{C.RESET}", file=sys.stderr)
    for note in config_notes:
        print(f"{C.YELLOW}{note}{C.RESET}", file=sys.stderr)

    # Saving is a thing to do instead of collecting rather than before it.
    # Nothing has been bound or started at this point, so a run that only
    # wanted a file writes one and goes, and never has to be interrupted to
    # stop.
    if args.save_config is not None:
        # A bare --save-config writes ~/.nettail/nettail.conf, which is also
        # the second place the search looks, so the file being written is
        # very often the file that was just read. A token in it would
        # otherwise be dropped on the way through, since one is never written
        # out, and the next restart would mint a fresh one and quietly break
        # every bookmark. Putting it back where it already was is not the same
        # act as writing it somewhere new, and only the first is allowed.
        keep = (("web_token",)
                if "web_token" in settings
                and config.same_file(args.save_config, config_path) else ())
        written = config.write(ap, args, args.save_config, baseline, keep)
        print(f"{C.GREY}settings written to {written}{C.RESET}",
              file=sys.stderr)
        return

    # Fetching a database is the other thing done instead of collecting, and
    # sits beside saving a file for the same reason: nothing is bound and
    # nothing is started yet, so a run that only wanted a current database
    # gets one and goes rather than having to be interrupted to stop.
    #
    # Before the marking block below rather than inside it, because this is
    # not a run that marks anything and does not need --country to have been
    # asked for. It hands its status straight out, which is what makes the
    # flag usable from a script.
    if args.update_country_db:
        return update_country_db(args.country_db)

    # Countries, and the boundary that spells a flag out as two letters for a
    # terminal that was judged unable to draw one. Here rather than down with
    # the other startup work, for the reason the colour above is here: the
    # wrapping has to be in place before anything is written, and the first
    # thing written is the line at the end of this block.
    #
    # Asking for a database is asking for the marking, the way asking for a
    # size window asks for a dynamic scale. Nobody names a file for a feature
    # they did not want.
    if args.country or args.country_db:
        # Decided from stdout, as the colour question is, because there is one
        # terminal and that is where the display goes. The browser is never
        # asked: what it does with a flag is its own fonts' business, and it
        # is sent one whatever this terminal can manage.
        if not country.terminal_flags(args.country_style, sys.stdout):
            if not behind(sys.stderr, country.CodeStream):
                sys.stderr = country.CodeStream(sys.stderr)
            if not json_stdout and not behind(sys.stdout,
                                              country.CodeStream):
                # With the records on stdout it carries the two letter code in
                # a field of its own and never a flag, so there is nothing to
                # spell out. A run writing them to a file is drawing the table
                # here and wants the flags spelled exactly as any other does.
                sys.stdout = country.CodeStream(sys.stdout)
        note = country.load(args.country_db)
        if country.missing():
            # A search that came back with nothing is the one case worth
            # offering a fetch for, and `offer_country_db` decides whether
            # there is anybody to offer it to. A --country-db that names a
            # file which is not there is a typo and gets the note it always
            # got: fetching something else would be answering a question
            # nobody asked.
            note = offer_country_db(note)
        print(f"{C.YELLOW}{note}{C.RESET}" if note
              else f"{C.GREY}{country.describe()}{C.RESET}", file=sys.stderr)
    else:
        # A run that did not ask marks nothing, whatever a run before it in
        # this process asked for. Only the suite reaches main twice, and this
        # is what keeps its second run saying what a first run would have.
        country.close()

    # Treat SIGTERM like Ctrl-C so the summary still prints under systemd.
    def _term(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _term)

    # Names for the ports the system database has no answer for, mdns among
    # them. Loaded before anything is decoded, so that one flow is never named
    # differently from the next, and skipped entirely when it was not wanted.
    if not args.no_supplemental_services:
        note = services.load()
        if note:
            print(f"{C.GREY}{note}{C.RESET}", file=sys.stderr)

    # lanname treats an unreadable hosts file as a warning on its own logger,
    # which is right for a library and useless here: this program configures no
    # logging, so the message would go nowhere. A bad path should still not
    # stop the collector, but a whole session of bare addresses because of a
    # typo has to be explained rather than left to be worked out.
    for path in args.hosts:
        try:
            with open(path, "r", encoding="utf-8", errors="replace"):
                pass
        except OSError as exc:
            print(f"{C.YELLOW}could not read hosts file {path}: {exc}"
                  f"{C.RESET}", file=sys.stderr)

    resolver = Resolver(
        mode=args.resolve,
        hosts_files=args.hosts,
        workers=args.resolve_workers,
        resolve_public=args.resolve_public,
        fqdn=args.fqdn,
        timeout=args.resolve_timeout,
    )

    # Where the records go, opened before the port is taken so that a path
    # that cannot be written fails on its own account rather than after a bind
    # error has had first say. A file is announced, for the reason the settings
    # file is: a run quietly appending somebody's flows to a path that came out
    # of a config file found in the working directory should say where they are
    # going. stdout announces nothing, because the records themselves are the
    # announcement and a line about them would be the one thing on the stream
    # that is not a record.
    records = None
    if args.json is not None:
        try:
            records = jsonout.Records(args.json)
        except OSError as exc:
            ap.error("cannot write JSON records to %s: %s" % (args.json, exc))
        if not records.is_stdout:
            print("appending JSON records to %s" % args.json, file=sys.stderr)

    flow_store = store.DisabledStore()
    if store.enabled(args):
        try:
            flow_store = store.FlowStore(
                args.flow_store,
                args.flow_retention_days,
                prune_every=args.flow_prune_every,
                commit_every=args.flow_commit_every,
            )
        except (OSError, sqlite3.Error, RuntimeError) as exc:
            # Fatal whether the path was typed or is the default. Carrying on
            # without a history would leave the browser unable to scroll back
            # or replay, with only a line in the scrollback saying why, so the
            # run stops and says what to do instead. Since the store is on by
            # default, somebody who never asked for one can arrive here, which
            # is what the second half of the message is for.
            ap.error("cannot write flow history to %s: %s. Give --flow-store "
                     "a path that can be written, or --flow-store %s to run "
                     "without one" % (args.flow_store, exc, store.OFF))

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    except OSError:
        pass
    sock.bind((args.bind, args.port))
    # The port as bound rather than as asked for. They differ only for a port
    # of zero, which has the system pick a free one, and then the banner is the
    # only place anybody can learn which it picked. The socket is asked only in
    # that case, since any other answer would be the number already in hand.
    listen_port = sock.getsockname()[1] if args.port == 0 else args.port

    # The bus everything a browser sees goes through. Created whatever the
    # flags say, because every publish site guards on whether anything is
    # actually attached and an unsubscribed bus answers that with an attribute
    # lookup. Nothing subscribes to it until the server below starts.
    bus = Feed()
    # Where a browser's key presses wait for the receive loop to notice them.
    # Bounded, because a script pressing keys faster than the loop turns is the
    # only thing that can fill it, and unbounded memory is a poor answer to
    # that. A person cannot reach the limit.
    key_queue = queue.Queue(maxsize=KEY_QUEUE_MAX)
    # And where a browser's questions about a flow wait for the same loop.
    # Bounded for the same reason and more tightly, since answering one is
    # real work rather than a dispatch; `web.ASK_QUEUE_MAX` says how much.
    ask_queue = queue.Queue(maxsize=ASK_QUEUE_MAX)
    # And where the questions answered out of the flow store wait: a tab back
    # from the background asking for the flows it missed, and a tab scrolling
    # up asking for older ones. Answered on this thread too, and not for
    # tidiness: the store's SQLite connection was opened here and refuses
    # every other thread, and the request thread that used to read it was met
    # with exactly that refusal, after the greeting had gone out, on every
    # return from the background.
    lookup_queue = queue.Queue(maxsize=LOOKUP_QUEUE_MAX)
    # And where a search's records wait to be drawn. The request thread has
    # walked the store already, on a read-only connection of its own; what a
    # row looks like is still decided here, from the display settings and the
    # size scale this thread owns, so the records come here to be made into
    # rows and the answer goes back on the job.
    search_queue = queue.Queue(maxsize=SEARCH_QUEUE_MAX)
    # The flows a browser may still ask about, keyed by the serial `web_flow`
    # stamped on each and bounded per watcher; `detail.Ring` says why per
    # watcher is the bound that matters.
    detail_ring = detail.Ring()
    # What the next flow published to a browser will be called. Never reset,
    # not even by the c key: a page holding rows from before a clear must not
    # find them answered by flows from after it.
    flow_serial = [0]
    # Keys are read between datagrams, so how long the socket is allowed to
    # wait is also how long a keypress can sit unanswered on a quiet network.
    # A browser's key press waits the same way, which is why the quarter second
    # is asked for whenever either keyboard is live rather than only the local
    # one: without it a button pressed in a browser would sit unanswered for a
    # second at a time on a network with nothing on it.
    keyboard = Keyboard()
    keys_on = not json_stdout and keyboard.start()
    sock.settimeout(0.25 if (keys_on or args.web) else 1.0)

    # Everything about reading the wire belongs to the decoder: templates,
    # sequence numbers, advertised sampling rates and the counters over all
    # three. Held under the old names so the summary, the status bar and the
    # keys go on asking the same questions of the same objects.
    decoder = Decoder()
    # The one thing on that list the decoder notices and says nothing about.
    # Swapped in before a byte is read, so that an exporter's opening burst of
    # templates, which is what its first datagrams usually are, is caught.
    if args.templates:
        decoder.templates = WatchedTemplates()

    def watch_templates():
        """Install that store later, for a t key pressed on a quiet run.

        Idempotent because the key can be pressed any number of times and
        because a run that started with --templates already has one; swapping
        in a fresh store would throw away every template learned so far and
        report them all again as though the exporter had resent them.
        """
        if not isinstance(decoder.templates, WatchedTemplates):
            decoder.templates = WatchedTemplates()

    stats = decoder.stats
    sampling = decoder.sampling
    sequences = decoder.sequence
    tally = Tally()

    sticky = StickyHeader()
    sticky_on = False
    rates = Rates()
    bar = StatusBar(sticky=sticky)

    controls = Controls(args, scale, resolver, sticky, stats, tally, sequences,
                        bar=bar, on_clear=bus.clear,
                        on_templates=watch_templates)
    # Attached rather than passed in: the report has to read the start time
    # from the controls themselves, since the c key moves it.
    #
    # Teed rather than printed, so that a browser watching gets the report and
    # the host list at the moment the terminal does. The listing the ? key
    # prints goes the same way, and is wired here rather than left inside
    # Controls because the tee is this module's to arrange.
    controls.summary = lambda: tee(
        bus, "summary",
        lambda out: write_summary(stats, tally, resolver, sequences, sampling,
                                  args, controls.started, out=out))
    def show_hosts():
        # The list is taken once and rendered from, because this is the block
        # that may be rendered for each reader separately and the two must be
        # looking at the same addresses.
        seen = resolver.local_hosts()
        tee(bus, "hosts",
            lambda out: write_hosts(resolver, out=out, hosts=seen),
            per_reader=True)

    controls.hosts = show_hosts
    def listing():
        """The ? listing, to each view with the keys that view can press.

        The one place the two are deliberately shown different text rather than
        the same characters. A browser can press none of the escape key, the QR
        key and the sticky header key, so a listing offering any of them would
        advertise something the control route then refuses. Everything else it
        can press, this key included, which has no button of its own precisely
        because the drawer is already the list.

        It goes straight at stderr rather than through `controls.out`, which is
        a tee: a listing written there would be published a line at a time,
        each line dressed as a reply to a key nobody pressed.
        """
        write_keys(sys.stderr)
        if bus.active:
            buffer = io.StringIO()
            write_keys(buffer, keys=web_keys())
            bus.prose("keys", for_web(buffer.getvalue()))

    controls.listing = listing
    controls.out = _ProseTee(bus, sys.stderr)

    def take_snapshot():
        return snapshot(stats, tally, resolver, sequences, sampling, scale,
                        args, controls, rates)

    # Whether the port mismatch above has been reported. In a one element list
    # for the reason `shown_flows` below is: the receive loop writes it and it
    # is read in the same nested scope.
    port_told = [False]
    # Whether a search's rows that could not be drawn have been reported. Once
    # a run, as the port above is, for the reason written in `answer_search`.
    draw_told = [False]
    # Whether a stored row a replay or a scroll back passed over has been
    # reported. Once a run too: any watcher, a --web-readonly one included,
    # brings on a replay by returning from the background, and a damaged row
    # is met again on every one of them.
    stored_told = [False]
    # Refused origins on their way to stderr. The flag's value is the origin
    # the server holds, both having been through `web_url_arg`.
    origin_reports = OriginReports(public=args.web_url)

    # Flows that have passed the display filter. In a one element list rather
    # than a bare integer because `web_status` below reads it and the receive
    # loop writes it, and both are nested in this function: a plain name would
    # need `nonlocal` in one of them for no gain over a box that is simply
    # mutated.
    shown_flows = [0]

    # When the shared status clock last struck. Zero rather than now, so
    # that the first pass round the loop produces a snapshot and a browser
    # connecting immediately has figures to show rather than an empty
    # footer until the interval elapses.
    last_status = 0.0

    # The session `--resume` keeps, and whether this run picked one up. Built
    # after everything it describes and before the bar and the header start,
    # because what the keys had set is among what it puts back and two of
    # those settings decide whether either of them starts at all. Built before
    # the first key too, so that what it notes as this run's starting settings
    # is what the command line and the settings file said, which is what the
    # next restart compares against. Its line goes in the banner rather than
    # out now: starting the header clears the screen.
    #
    # A session is kept in the flow store, so `--resume` with the store off
    # has nowhere to keep one. That is said and the run goes on without it,
    # rather than refused, because the two can arrive from different places:
    # `resume = true` in a settings file and `--flow-store off` typed for a
    # throwaway run is the command line overriding the file, which is what it
    # does everywhere else, and an error there would be the file winning.
    #
    # And a run with a store that was not asked to resume lets a saved session
    # go, so that leaving the flag out means starting afresh for good. Kept,
    # it would come back weeks stale the next time the flag was given, without
    # the flows counted in between.
    resume = None
    resumed = False
    resume_line = None
    if args.resume and not store.enabled(args):
        resume_line = ("--resume keeps the session in the flow store, which "
                       "is off, so this run will not keep one")
    elif args.resume:
        resume = session.Session(flow_store, args, decoder, tally, scale,
                                 resolver, controls, detail_ring, shown_flows,
                                 flow_serial, every=args.resume_every)
        resumed, resume_line = resume.restore()
    elif flow_store.clear_session():
        flow_store.flush()
        resume_line = ("a session saved for --resume was let go, since this "
                       "run was not asked to resume it")

    if not json_stdout:
        # Whether there is going to be a bar has to be settled before the
        # header starts, since the header writes the one scroll region the two
        # of them share and has to know how many rows are left for it.
        bar_on = not args.hide_status and bar.usable()
        sticky.bottom_reserved = STATUS_ROWS if bar_on else 0

        # Claim the top row before anything is printed: starting the sticky
        # header clears the screen, so a banner written first would be wiped.
        if args.sticky_header:
            sticky_on = sticky.start()
            if not sticky_on:
                # The rows the header itself needs, plus any the bar has
                # already spoken for, since that is the figure it was actually
                # measured against and the one the reader has to act on.
                needed = MIN_STICKY_ROWS + sticky.bottom_reserved
                print(f"{C.YELLOW}--sticky-header needs a terminal with scroll "
                      f"region support and at least {needed} rows; "
                      f"falling back to --header-every{C.RESET}", file=sys.stderr)

        # Nothing is said when this cannot start: unlike the header it was
        # never asked for, so its absence is not news.
        if bar_on and not bar.start():
            # The window changed size between being asked and being claimed.
            # Hand the rows back rather than leave the header holding two it
            # has no use for. Nothing has been printed yet, so the repaint
            # that proves it costs nothing.
            sticky.bottom_reserved = 0
            sticky.repaint()

    # Started after the sticky header and the bar have settled what they are
    # doing, because starting the header clears the screen and a URL printed
    # before that would be wiped off it. Anything this has to say is therefore
    # said in the banner below rather than on its own.
    web = None
    web_url = None
    web_warnings = []
    def passed_over(exc, ingest_id):
        """Say once a run that a stored row was skipped for want of reading it.

        A replay and a scroll back both read rows on this thread, which is the
        receive loop and has nothing above it to catch what they raise. A row
        is whatever a store kept, and one that will not decode, or decodes into
        something `stored_flow` cannot draw, used to stop the collector the
        first time a tab came back from the background. Skipping it is better
        than failing the whole read, since a replay that stopped at a bad row
        would stop at it on every reconnect. As a repr, for the reason
        `answer_search` gives.

        The line names the row, so that it can be found and taken out, and
        the place that raised, which is what tells a damaged row from a fault
        in this program: the guard catches everything, and a draw that every
        stored row fails would otherwise read as a store with nothing in it.
        """
        if stored_told[0]:
            return
        stored_told[0] = True
        frames = traceback.extract_tb(exc.__traceback__)
        where = (f" at {os.path.basename(frames[-1].filename)}:"
                 f"{frames[-1].lineno}" if frames else "")
        print(f"{C.YELLOW}stored flow {ingest_id} could not be read and was "
              f"skipped: {exc!r}{where}{C.RESET}", file=sys.stderr)

    def stored_since(after_ingest, term):
        """The stored rows after this id, as the browser needs them.

        The durable store is the long tail and the live queue is the edge. What
        a tab gets back is whatever the store still has plus whatever this
        process has accepted since, so there is no gap between restored rows and
        new live ones while a commit is still buffered: the read and the write
        share a connection, and a transaction sees its own rows.

        Bounded at the query, to `HISTORY_SCAN` rows, because this runs where
        datagrams wait: a filtered replay has to look at a row to know whether
        it counts, and left unbounded a sparse term over days of history was a
        read of every row since the cursor while packets queued behind it.
        Rows past the bound are not replayed, which is the cap `RESTORE_MAX`
        already puts on an unfiltered one.
        """
        folded = term.casefold() or None
        flows = []
        number = max(flow_serial[0], after_ingest)
        for row in flow_store.since(after_ingest, limit=HISTORY_SCAN):
            try:
                record = stored_record(row["record_json"], row["ingest_id"])
                if folded is not None and folded not in {
                        t.casefold() for t in filter_terms(record, resolver)}:
                    continue
                flow = stored_flow(record, number=number + 1)
            except Exception as exc:  # passed over, said, and never fatal
                passed_over(exc, row["ingest_id"])
                continue
            number += 1
            flows.append(flow)
            if len(flows) >= RESTORE_MAX:
                break
        if number > flow_serial[0]:
            flow_serial[0] = number
        return flows

    def restore_flows(client, after_ingest, term):
        """Replay what one returning client missed, then let it go live.

        Called on this thread, from the loop below, because the store's
        connection is this thread's and because only this thread can promise
        the replay ends where the live flows begin: it writes every row and
        skips a blocked client, so nothing lands between the read and the
        release. The release is unconditional. A client left blocked is a
        stream that greeted and then said nothing, which is what a reader
        would take for a page that has stopped working.
        """
        try:
            if store.enabled(args):
                try:
                    flows = stored_since(after_ingest, term)
                except sqlite3.Error as exc:
                    # A read that fails is worth a line, since the tab is
                    # about to carry on as if nothing had been missed. Said
                    # here rather than from the request thread, which may not
                    # print.
                    print(f"{C.YELLOW}flow history could not be read for a "
                          f"returning browser: {exc}{C.RESET}", file=sys.stderr)
                else:
                    bus.restore(client, flows)
        finally:
            bus.release(client)

    def history_flows(client, before, term, ask):
        """Answer a tab scrolling up with stored flows older than it holds.

        Walks the store backwards from `before` in chunks, newest first, and
        stops at `HISTORY_ROWS` matches or `HISTORY_SCAN` rows read, whichever
        is first. A row that will not read is passed over as a replay passes
        over it, so the page can be sent fewer rows than matched, and the
        cursor still goes past it. The filter is applied here for the reason
        the live one is, with the same terms `publish_flow` matches on: a
        service name and a hostname are what this machine calls them and are
        not in the file. The oldest row the walk reached goes back as the next
        cursor, so a filtered walk that found nothing still makes progress,
        and `more` says whether there is anything older to walk into at all.

        The rows are numbered on from the serial the live ones are, in the
        order the page will show them, and are not put in the details ring:
        a click on one is answered from the addresses it carries, the way a
        replayed row is.
        """
        folded = term.casefold() or None
        found = []
        cursor = before
        more = True
        scanned = 0
        while more and len(found) < HISTORY_ROWS and scanned < HISTORY_SCAN:
            chunk = flow_store.before(cursor, HISTORY_ROWS)
            more = len(chunk) == HISTORY_ROWS
            for row in chunk:
                if len(found) >= HISTORY_ROWS:
                    # Rows are left in this chunk, so there is more whatever
                    # the chunk's own length said.
                    more = True
                    break
                scanned += 1
                cursor = row["ingest_id"]
                try:
                    record = stored_record(row["record_json"],
                                           row["ingest_id"])
                    if folded is not None and folded not in {
                            t.casefold()
                            for t in filter_terms(record, resolver)}:
                        continue
                except Exception as exc:  # passed over, as in a replay
                    passed_over(exc, row["ingest_id"])
                    continue
                found.append(record)
        found.reverse()
        number = flow_serial[0]
        flows = []
        for record in found:
            try:
                flow = stored_flow(record, number=number + 1)
            except Exception as exc:  # passed over, as in a replay
                passed_over(exc, record["_ingest_id"])
                continue
            number += 1
            flows.append(flow)
        flow_serial[0] = number
        bus.history(client, flows, asked=ask, before=cursor, more=more)

    def lookup(kind, client, ingest_id, term, ask):
        """One entry off the lookup queue, on this thread."""
        if kind == "after":
            restore_flows(client, ingest_id, term)
            return
        try:
            history_flows(client, ingest_id, term, ask)
        except sqlite3.Error as exc:
            print(f"{C.YELLOW}flow history could not be read for a browser "
                  f"scrolling up: {exc}{C.RESET}", file=sys.stderr)
            # Said to be a failure and not the start of the history: the
            # cursor stays where it was, `more` stays true, and the page
            # asks again on the next scroll rather than writing the line
            # that says there is nothing older.
            bus.history(client, [], asked=ask, before=ingest_id,
                        more=True, failed=True)

    def search_answer(job):
        """A search's records drawn as rows, with the words that go with them.

        Drawn the way a scroll back draws a stored row, from the record and
        the header it carries, under whatever the keys say now, with two
        differences. A searched row is not a live row: it was counted when it
        arrived, it cannot be clicked, and so it takes no serial and goes in
        no ring. And its names come from the record through `StoredNames`,
        never from the resolver, because what a name resolves to today is not
        what it was then, and asking would start a lookup for every address
        in a page of history.

        A day line goes above the first row and above any row whose day
        differs from the one before, the first compared with the day the last
        page ended on, which the cursor carried. The day is the one the TIME
        cell prints, so the time a row is drawn at is worked out once here
        and handed to `row_cells`, rather than left to it: that is what keeps
        a record with no `_timestamp` under the date its cell shows.
        """
        ask, result = job.ask, job.result
        rows = []
        day = ask.day
        edge = None
        for record in result.records:
            hdr = stored_header(record)
            when = record.get("_timestamp")
            if when is None:
                when = flow_timestamp(record, hdr)
            plain, cells = web_cells(record, hdr, StoredNames(record), when)
            drawn_on = search.day_of(when)
            if drawn_on != day:
                rows.append({"day": search.day_text(drawn_on)})
                day = drawn_on
            rows.append({
                "cells": cells,
                "extra": [for_web(line) for line in extra_lines(record, args)],
            })
            edge = plain[0].strip()
        shown = ask.shown + len(result.records)
        # A position of None is a walk that passed no row at all, which only
        # an exhausted one can be, and an exhausted one uses neither.
        reached = (result.position.received if result.position is not None
                   else None)
        sentence, button = search.summary(shown, result.exhausted,
                                          result.timed_out, ask.query.newest,
                                          edge, reached)
        cursor = None
        # Only where there is more to find. The handler refuses a cursor whose
        # bounds are the wrong way round, and that is safe because a range
        # holding nothing is exhausted on its first page and never gets one.
        if not result.exhausted:
            cursor = {"at": list(result.position), "shown": shown, "day": day,
                      "lo": ask.query.lo, "hi": ask.query.hi}
        return {"rows": rows, "summary": sentence, "button": button,
                "cursor": cursor, "countries": country.showing(),
                "credit": country_credit()}

    def answer_search(job):
        """Draw one search and put the answer where its request thread waits.

        Exactly one reply goes on the job, and nothing here may block or let
        an exception out: this is the receive loop, and a stored record is
        whatever an exporter sent and a store kept, so a row that cannot be
        drawn is answered as a history that could not be read rather than
        taking the collector down with it. A job whose request thread has
        stopped waiting is skipped before anything is drawn for nobody.
        """
        if job.abandoned.is_set():
            return
        failure = None
        try:
            answer = search_answer(job)
        except Exception as exc:  # answered, said, and never fatal
            failure = exc
            answer = {"error": SEARCH_UNREADABLE}
        try:
            job.reply.put_nowait(answer)
        except queue.Full:
            # Room for one, and this is the only thing that puts there, so
            # this is a job somebody put twice. The first answer stands.
            pass
        if failure is not None and not draw_told[0]:
            # Said after the reply rather than before it, so that the reader
            # waiting on the request thread has an answer whatever writing
            # to this terminal does. As a repr, which escapes anything a
            # record held that a terminal would take for a control sequence.
            #
            # Once a run, and the reply above is unchanged by it. The route
            # is open to anybody holding the token, watchers given a
            # --web-readonly URL included, and one record that will not draw
            # fails every search that reaches it, so saying it per search
            # would let anyone who can search write a line on this terminal
            # as often as they cared to press the button.
            draw_told[0] = True
            print(f"{C.YELLOW}a search's rows could not be drawn: "
                  f"{failure!r}{C.RESET}", file=sys.stderr)

    if args.web:
        web_keyset = set()
        if not args.web_readonly:
            allowed = {key for key, _doc in web_keys()}
            web_keyset = {
                KEY_CHARS.get(key, key) for key in allowed
            } & set(controls.actions())
        web = WebInterface(bus, key_queue, web_keyset, bind=args.web_bind,
                           port=args.web_port, token=args.web_token,
                           readonly=args.web_readonly, hosts=args.web_host,
                           public=args.web_url, asks=ask_queue,
                           # Only with a store to answer from. The queue is
                           # what tells the server there is one, and handed
                           # over regardless it advertised a replay and a
                           # scroll back on every run, which suppressed the
                           # missed-flow note and let the wheel clear Follow
                           # for nothing.
                           lookups=(lookup_queue if store.enabled(args)
                                    else None),
                           # A search too, for the same reason: with no store
                           # there is nothing to search, and the queue and the
                           # path together are what offer one.
                           searches=(search_queue if store.enabled(args)
                                     else None),
                           store_path=(args.flow_store if store.enabled(args)
                                       else None),
                           columns=(web_columns() if store.enabled(args)
                                    else ()))
        try:
            # Bound but not yet answering. The greeting a browser is met with
            # has to be in place before the first one can arrive, and it cannot
            # be built until the URL is known, which is what binding settles.
            web_url = web.bind()
        except OSError as exc:
            web = None
            web_warnings.append(
                f"{C.RED}the web interface could not bind "
                f"{args.web_bind}:{args.web_port}: {exc}. The collector is "
                f"running without it.{C.RESET}")
        else:
            # The address the socket actually got, rather than what was asked
            # for: `--web-bind localhost` is a loopback bind and should not be
            # warned about as though it were a routable one.
            if not is_loopback(web.bound_addr):
                web_warnings.append(
                    web_bind_warning(args.web_bind, args.web_port))
            # A session that survives a restart is half of what a browser left
            # open needs; the other half is an address that still works, and
            # the token is in it. One made up for this run is made up again
            # at the next, and the tab is then refused however much of the
            # session came back, so a run asked to resume says so here.
            if (args.resume and store.enabled(args)
                    and args.web_token is None):
                web_warnings.append(
                    f"{C.YELLOW}the token in that URL was made up for this "
                    f"run, so a browser left open cannot reconnect after a "
                    f"restart: set {WEB_TOKEN_ENV} in the environment, or "
                    f"give --web-token, to keep one{C.RESET}")

    def write_banner(out, qr_key=False):
        """What a session opens with: where it is listening, and how it is set.

        Gathered into a function so that the same characters can be printed
        here and handed to a browser, which needs them as much as this terminal
        does and cannot be given them by watching, since a browser that
        connects an hour in was not here when they were printed. They travel in
        the greeting instead, which is why this builds text rather than
        printing it directly.

        `qr_key` is the one line the two readers are not shown alike, and it is
        rendered twice for the reason `tee` renders the host list twice: the
        difference is in the words and not only in their dress. The q key is
        kept back from a browser, so offering it one would advertise something
        the control route then refuses, which is the objection `controls.listing`
        exists to answer for the escape key. Rendering the banner twice is free
        here in a way it is not there, because everything on it is settled
        before the first datagram and nothing in it reads live state.
        """
        print(f"{C.BOLD}Listening for NetFlow/IPFIX on "
              f"{args.bind}:{listen_port}{C.RESET}", file=out)
        statics = (f"  |  static entries: {len(resolver.static)}"
                   if resolver.static else "")
        print(f"{C.GREY}Hostname resolution: {MODE_DESC[args.resolve]}"
              f"{statics}{C.RESET}", file=out)
        print(f"{C.GREY}v9 and IPFIX exporters resend templates periodically. "
              f"Data records before the first template are counted as deferred."
              f"{C.RESET}", file=out)
        if web_url:
            print(f"{C.BOLD}Web interface: {web_url}{C.RESET}", file=out)
            # The server's names rather than the flag's, since a name from
            # --web-url is among them and is what the URL carries then.
            reach = web_reach_note(web.bound_addr, web.hosts)
            if reach:
                print(f"{C.GREY}{reach}{C.RESET}", file=out)
            if qr_key:
                print(f"{C.GREY}press {QR_KEY} for a QR code of that URL"
                      f"{C.RESET}", file=out)
            if args.web_readonly:
                print(f"{C.GREY}The browser is watching only; keys are not "
                      f"taken from it.{C.RESET}", file=out)
        if keys_on:
            print(f"{C.GREY}{KEY_HELP}{C.RESET}", file=out)
        if store.enabled(args):
            note = store.describe(
                args.flow_store,
                args.flow_retention_days,
                args.flow_prune_every,
                args.flow_commit_every,
            )
            print(f"{C.GREY}{note}{C.RESET}", file=out)
        if resume_line:
            # Grey for a session picked up, and yellow for every way of
            # starting from nothing that a line is written for: one that could
            # not be read, one let go, or a store with nowhere to keep one.
            # Starting afresh is the surprising outcome under either flag.
            print(f"{C.GREY if resumed else C.YELLOW}{resume_line}{C.RESET}",
                  file=out)
        for warning in web_warnings:
            print(warning, file=out)


    # The QR key is offered only where it can be answered: it needs a web
    # interface to point at and a keyboard to be pressed on. Whether the window
    # is wide enough for the symbol is not asked here and deliberately so, since
    # a window can be resized between this line and the keypress, and the key
    # answers a narrow one with the URL by itself rather than with nothing.
    qr_on = bool(web_url) and keys_on

    if web_url:
        def show_qr():
            """The QR block, to the terminal and to the terminal alone.

            Written straight at stderr rather than through `controls.out`,
            which is a tee: the key is kept back from the browser, so
            publishing the symbol would send it somewhere nobody asked for it,
            a line at a time and dressed as replies to a key nobody pressed.

            The window is measured on every press rather than once at startup,
            because it can be resized between the two. It is measured on the
            stream the block is going to, which is not the one
            `shutil.get_terminal_size` would have asked about, and against the
            scroll region rather than the whole terminal: a sticky header and
            a status bar have taken rows off either end, and a symbol whose
            top has scrolled out of the region is exactly as unreadable as one
            cut off at the side.
            """
            columns, lines = qr_window(sys.stderr)
            reserved = ((HEADER_ROWS if sticky.active else 0)
                        + (STATUS_ROWS if bar.active else 0))
            write_qr(web_url, size=(columns, lines - reserved))

        # Set from the URL rather than from `qr_on`, which also asks whether
        # the keyboard is live. The two differ only in a state no keypress can
        # reach, and the hook being None is how the key says there is no web
        # interface, which would be the wrong thing to say about a run that
        # has one.
        controls.qr = show_qr

    # Printed even with the records on stdout, where it goes to stderr on its
    # own and the flows have stdout to themselves. It is worth printing there
    # too: the URL is on it, and a run with the web interface up and no way to
    # find out where it is would be a poor joke.
    banner = io.StringIO()
    write_banner(banner, qr_key=qr_on)
    sys.stderr.write(banner.getvalue())
    sys.stderr.flush()
    # The browser's copy, which differs from the terminal's in the one line
    # above and in nothing else, so it is rendered a second time only when
    # there is a difference to render.
    if qr_on:
        web_banner = io.StringIO()
        write_banner(web_banner, qr_key=False)
        banner_text = web_banner.getvalue()
    else:
        banner_text = banner.getvalue()
    bus.set_hello({
        "nettail": __version__,
        "banner": for_web(banner_text),
        # The columns and the keys as the terminal knows them, so that the page
        # builds its table head and its buttons from what this program actually
        # does rather than from a second list written down in the page and left
        # to go stale. Nothing about the display is spelled out twice.
        "columns": web_columns(),
        "keys": [{"key": key, "doc": doc} for key, doc in web_buttons()],
        # Every key the browser may press, as the characters a keypress
        # actually produces. A superset of the buttons above: the help key
        # is pressable and has no button, because the drawer is already
        # the answer it would print.
        "pressable": sorted(KEY_CHARS.get(key, key)
                            for key, _doc in web_keys()),
        "modes": dict(MODE_DESC),
        "readonly": bool(args.web_readonly),
        "json": json_stdout,
        # How often the details dialog re-asks, in seconds, with 0 meaning
        # never. In the greeting because this is where a browser learns how
        # the collector was started, beside readonly and json, and because it
        # cannot change while the process lives.
        "detail_refresh": float(args.web_detail_refresh),
        # Which process this is. A tab that loses its stream and finds this
        # different on the way back knows the collector was restarted rather
        # than merely out of reach, and says so: flows sent while it was down
        # were never received, by it or by anything, and that is a gap worth
        # a line. Random rather than a start time, which two runs in one
        # second would share.
        "run": secrets.token_urlsafe(8),
        # Whether this process picked up a saved session. Without one the
        # figures start again, and a tab's arithmetic across the restart
        # would subtract one session's count from another's.
        "resumed": bool(resumed),
    })

    # Only now does it start answering. Serving before the greeting was set
    # left a window, small but reachable by a bookmarked tab reconnecting the
    # instant the port came back, in which a browser was handed an empty
    # greeting: no columns, no buttons, and no second chance at either, since
    # the page takes the greeting once and builds its table from it.
    if web is not None:
        web.serve()

    if not json_stdout:
        print("", file=sys.stderr)
        if not sticky_on:
            print(C.BOLD + HEADER_LINE + C.RESET)

    def web_status(snap):
        """The status snapshot, with its figures already written out.

        The numbers are spelled here rather than in the page because
        `values.py` is where this program decides what a megabyte and a minute
        and a half look like, and a second opinion written in JavaScript would
        be a second thing to keep in step with it. The raw snapshot travels
        alongside, so anything the page wants to do arithmetic on it can.
        """
        talker = snap["top_talker"]
        return {
            # How many flows have passed the display filter since the run
            # started, which is precisely how many a browser would have been
            # shown. A tab that disconnects while it is hidden cannot count
            # what it missed, because nothing reached it, so it notes this
            # figure on the way out and subtracts on the way back. Not
            # `snap["flows"]`, which counts every flow decoded: under
            # --external-only that is a different and much larger number, and
            # the point of the count is to say what was missed rather than
            # what happened.
            "flows_shown": shown_flows[0],
            # Whether anything on the page will have a flag on it. The browser
            # asks for the flags font when this is true and never otherwise,
            # so a run without --country costs it nothing. It is here rather
            # than in the greeting because the g key moves it, and a status
            # frame follows any key within a repaint interval.
            "countries": country.showing(),
            # Which keys are showing as on, keyed as the page keys its
            # buttons. It comes from the collector for the reason the buttons
            # and the table head do: a list of which keys are settings, kept
            # in the page, is a second list to go stale, and this one had.
            # Sent on the status rather than in the greeting because every one
            # of them moves, and a status frame follows any key within a
            # repaint interval.
            "toggles": controls.web_toggles(),
            # The credit the database in hand asks for, as the words and the
            # address rather than as anything the page could mistake for
            # markup, or null where none is owed. DB-IP's licence asks a page
            # showing their data for a link back, and this is the only reader
            # that can be given one, so the browser is told what to write and
            # where to point it and the page writes down neither. Sent on a
            # database being loaded rather than on the marking being on: a
            # flag the g key turned off is still up in the rows above it.
            "credit": country_credit(),
            "snap": snap,
            "shown": {
                "elapsed": human_clock(snap["elapsed"]),
                "flows": human_count(snap["flows"]),
                "packets": human_count(snap["packets"]),
                "bytes_rx": human_bytes(snap["bytes_rx"]),
                "bit_rate": human_bits(snap["bit_rate"]),
                "flow_rate": human_count(snap["flow_rate"]),
                "peak": human_bits(snap["peak"]) if snap["peak"] else "",
                "scale_top": human_bytes(snap["scale_top"]),
                "external": human_bytes(snap["external_bytes"]),
                "inbound": human_bytes(snap["inbound"]),
                "outbound": human_bytes(snap["outbound"]),
                "resolve": MODE_DESC[snap["resolve"]],
                # The flag, always, whatever this terminal was judged able
                # to draw: nothing on this route passes a terminal, so there
                # is nothing here to spell it out for.
                "talker": (f"{talker[0]}{country.mark(talker[0])}"
                           + (f" ({talker[1]})" if talker[1] else "")
                           + f"  {human_bytes(talker[2])}") if talker else "",
            },
        }

    def web_cells(rec, hdr, names, when):
        """One flow's cells as a browser draws them, with the plain text of each.

        The one place a browser's row is built, live, replayed, scrolled back
        to or searched for, so that every one of them is drawn at
        `WEB_ENDPOINT_WIDTH`. Two copies of this call could drift apart, and
        one that lost the width would draw at the terminal's and cut a long
        name short with an ellipsis the live row never had. Only the names
        and the time differ between callers: the resolver for a row going out
        now and `StoredNames` for a searched one, and the time a stored row
        prints. The plain half is for a caller that quotes a cell, as a
        search's summary quotes the last row's time, and is returned as a list
        of the plain cells, in the order the browser's are.
        """
        drawn = row_cells(rec, hdr, args, names, scale,
                          endpoint_width=WEB_ENDPOINT_WIDTH, when=when)
        return ([plain for plain, _painted in drawn],
                [for_web(unpad(painted)) for _plain, painted in drawn])

    def web_flow(rec, hdr, record=None, n=None, when=None):
        """A flow as a browser needs it: the cells to draw, and the record.

        The cells come from the same function the terminal row comes from,
        escape codes and all, which is what stops the two views drifting. A
        page could not work them out for itself in any case: a service name is
        whatever this machine's services database calls that port, and no
        amount of care in a browser reproduces that.

        The record rides along because it is the shape `--json` prints, and
        the details dialog is what wanted it. Both halves are assembled only
        when somebody is watching, and `record` lets the JSON branch hand over
        the one it has already built rather than have an identical second one
        made underneath it.

        The serial and the two ends are what make a row clickable. The serial
        is this program's own counter and means nothing outside the run: the
        page hands it back and the ring above turns it into the record and the
        header again. The ends travel beside it so that a row whose flow has
        since fallen out of the ring can still be asked about, since the
        endpoint and pair statistics are keyed by address and outlive any one
        flow.

        `when` is the time a stored row prints, passed on to `row_cells`.

        Only builds. `publish_flow` below sends it and keeps the record.
        """
        if n is None:
            flow_serial[0] += 1
            serial = flow_serial[0]
        else:
            serial = n
        return {
            "cells": web_cells(rec, hdr, resolver, when)[1],
            # What the p and v keys write under the row. Finished and
            # painted by the same function the terminal prints, so that the
            # two views cannot come to disagree about what a hardware address
            # or a decoded field looks like. Empty on the runs where both keys
            # are off, which is nearly all of them.
            "extra": [for_web(line) for line in extra_lines(rec, args)],
            "record": (record if record is not None
                       else flow_record(rec, hdr, resolver)),
            "n": serial,
            "ends": list(flow_endpoints(rec)),
        }

    def stored_flow(record, number=None):
        """A stored record as the browser needs it, rebuilt once here.

        A row replayed after a tab returns is still this collector's answer to
        what that flow looked like, so the page is given the same payload shape
        as a live row. The record already holds everything needed to rebuild it,
        and reading from the store through this path keeps the browser as the
        renderer rather than the reason the store freezes any display detail into
        its own schema.
        """
        return web_flow(record, stored_header(record), record=record, n=number,
                        when=record.get("_timestamp"))


    def publish_flow(rec, hdr, record=None):
        """Send one flow to the browsers whose filter it passes, and keep it.

        The terms a filter matches on are worked out only while some tab has
        a filter, since otherwise nothing would read them, and they stay here
        rather than riding in the payload: the collector does the matching, so
        a page is sent the flows it asked for and nothing it would throw away.

        The ring is filled here rather than at the tally, which is the other
        place every flow passes, because that one runs whether or not anybody
        is watching and this must cost nothing when nobody is. It is filled
        from what the feed says it delivered and to whom, which is what lets a
        record stay for as long as some tab could still be showing its row.
        """
        payload = web_flow(rec, hdr, record=record)
        terms = filter_terms(rec, resolver) if bus.filtering else None
        takers, attached = bus.flow(payload, terms)
        detail_ring.keep(payload["n"], (rec, hdr), takers, attached)

    def show(rec, hdr, record=None):
        """Put one flow on screen, with the header cadence around it.

        `record` is the JSON object for this flow where one has already been
        built, which is the case on a run writing them to a file, and None on
        a run that was asked for none. It is handed to `publish_flow` for the
        reason that function takes it at all: a browser watching a run that is
        also writing a file should not have a second copy of the record made
        for it.
        """
        if (not sticky.active and args.header_every and controls.lines
                and controls.lines % args.header_every == 0):
            print(C.BOLD + HEADER_LINE + C.RESET)
        render(rec, hdr, args, resolver, scale)
        # Published here rather than up beside should_show, because this is
        # the one point both a live flow and one replayed out of the pause
        # buffer pass through. Publishing at the filter instead would stream
        # flows to a browser while the terminal was still holding them, which
        # is the opposite of what the space key is for.
        if bus.active:
            publish_flow(rec, hdr, record=record)
        controls.lines += 1
        # While the bar is up it does the re-measuring for both of them, on a
        # clock rather than a line count. Two pollers with two ideas of how
        # many rows are spoken for is how the margins come to disagree with
        # what is drawn inside them.
        if not bar.active:
            sticky.check_resize()

    try:
        while True:
            # Before the socket, so keys are answered on a silent network too.
            key = keyboard.poll()
            while key is not None:
                controls.handle(key, ask=keyboard.read_line)
                key = keyboard.poll()
            # Browser keys, answered on this thread and by the same dispatch as
            # the terminal's, so there goes on being one place a key means
            # anything. The value is bound as a default argument rather than
            # closed over: the lambda is called before the loop comes round
            # again, but ruff cannot know that and the B rules are selected.
            while True:
                try:
                    web_key, web_value = key_queue.get_nowait()
                except queue.Empty:
                    break
                controls.handle(web_key,
                                ask=lambda _prompt, v=web_value: v)
            # And the questions, answered on this thread for a stronger reason
            # than the keys are: the tally is mutated here, so nothing else may
            # read it. What comes back is bounded by the ring, the prune cap
            # and `detail.DETAIL_ROWS`, so one of these is a few milliseconds
            # rather than a walk over a whole session.
            while True:
                try:
                    asked = ask_queue.get_nowait()
                except queue.Empty:
                    break
                # A browser that posted and then closed its tab leaves nothing
                # to publish to, and building the report for it would be work
                # done for nobody.
                if bus.active:
                    bus.detail(detail_for_web(
                        detail.report(asked, detail_ring, tally, resolver)))
            # And the questions answered out of the flow store, a replay for
            # a tab back from the background or older rows for one scrolling
            # up, for the reason `restore_flows` gives. Each is bounded by
            # the rows it may read, and the queue by how many tabs can be
            # attached at once.
            while True:
                try:
                    kind, client, ingest_id, term, ask = (
                        lookup_queue.get_nowait())
                except queue.Empty:
                    break
                # A tab that asked and closed before the loop came round
                # leaves nothing to send to, and reading thousands of rows
                # for it would be work done for nobody.
                if client.closed:
                    continue
                lookup(kind, client, ingest_id, term, ask)
            # And the searches, whose rows are drawn here and nowhere else.
            # Asked of nothing but the queue: not whether anybody is on the
            # stream, since the search page holds none and a live tab in the
            # background has given its own up, and not whether the display
            # is paused, which holds live rows and has none here to hold.
            # Either guard would leave every search to wait out its request
            # thread's patience. Here at the top of the loop, so that a turn
            # the socket timed out on reaches it as surely as a datagram does.
            while True:
                try:
                    job = search_queue.get_nowait()
                except queue.Empty:
                    break
                answer_search(job)
            # A request refused because its Host named another port, reported
            # on this thread for the reason browser keys are answered on it:
            # a line written from a request thread lands inside the scroll
            # region and takes the pinned header and the status bar with it.
            #
            # Once a run, and the flag is what makes it once. This is a fact
            # about how the collector was started rather than about the
            # request, so a second telling says nothing new, and saying it per
            # request would hand anybody who can reach the port a way to
            # scribble over the display for as long as they cared to.
            if web is not None and web.port_notice is not None:
                asked, web.port_notice = web.port_notice, None
                if not port_told[0]:
                    port_told[0] = True
                    print(web_port_note(asked, web.port, public=web.public),
                          file=sys.stderr)
            if web is not None:
                # Every refusal is accounted for, unlike the port, and how
                # many are printed is limited by time rather than to one: a
                # refusal needs the token, but --web-readonly hands the token
                # to people who are only meant to watch.
                origin_reports.report(*web.take_origin_notices())
            if controls.quit:
                break
            if not controls.paused and controls.held:
                for held_rec, held_hdr, held_record in controls.drain():
                    if json_stdout:
                        # With the records on stdout nothing was held back
                        # from it, only from the browser, so resuming owes the
                        # browser the flows and stdout nothing.
                        if bus.active:
                            publish_flow(held_rec, held_hdr, record=held_record)
                    else:
                        show(held_rec, held_hdr, record=held_record)

            # Once round the loop is a quarter second on a silent network and
            # one datagram on a busy one.
            rates.observe(stats["packets"], stats["flows"], stats["bytes_rx"])
            # One clock, two consumers. The bar used to decide for itself when
            # it was worth redrawing, which was fine while it was the only
            # thing wanting a snapshot. It is not any more, and it is absent in
            # exactly the arrangement the web interface is most useful in:
            # records on stdout never start it, the b key takes it away, and
            # redirected output leaves no room for it. Hanging the
            # browser's status on the bar's decision would leave the footer
            # dead in all three, so the loop keeps the clock and each of them
            # takes a snapshot or declines one without being able to starve
            # the other.
            now = time.time()
            snap = None
            if bar.active or bus.active:
                if now - last_status >= REPAINT_INTERVAL:
                    last_status = now
                    snap = take_snapshot()
                    if bus.active:
                        bus.status(web_status(snap))
            bar.update(lambda s=snap: s if s is not None else take_snapshot())
            if flow_store.prune_due(now):
                flow_store.prune(now=now)
            # A save commits, and commits the flows waiting beside it, so the
            # session goes to disk in the same commit as the flows it
            # describes and a crash loses the two from one moment.
            if resume is not None and resume.due(now):
                trouble = resume.save(now=now)
                if trouble:
                    print(f"{C.YELLOW}{trouble}{C.RESET}", file=sys.stderr)
            if flow_store.flush_due(now):
                flow_store.flush(now=now)

            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            # Taken here rather than after the decode, so that "received" is
            # when the datagram arrived rather than when this program got round
            # to it. On a busy link the two differ by whatever the decode cost,
            # and the figure is compared against the exporter's own clock.
            received = time.time()

            exporter = addr[0]
            # One call covers the version check, the templates, the counters
            # and both watches. What it will not do is print, so whatever it
            # noticed is drained and said here.
            message = decoder.decode(data, exporter)
            # Teed rather than printed, because the running commentary about
            # sampling and lost exports is the part of this a browser most
            # needs. Bound as a default argument rather than closed over: the
            # lambda is called before the loop comes round again, but ruff
            # cannot know that and the B rules are selected here.
            noticed = decoder.take_events()
            if noticed:
                tee(bus, "notice",
                    lambda out, seen=noticed: report_events(seen, args, out=out))
            # Drained on the same terms, and before the None below rather than
            # after it: a datagram whose later set is malformed has still
            # taught this collector the template in its earlier one, and the
            # shape of what is about to be read is worth more on a datagram
            # that went wrong than on one that did not.
            # Asked of the store and not of the flag, because a store that
            # is installed has to be drained on every datagram whatever the
            # key is doing. The flag decides what comes back, not whether the
            # list is emptied; the reasoning is on `take_templates`.
            if isinstance(decoder.templates, WatchedTemplates):
                shapes = decoder.templates.take_templates(args.templates)
                if shapes:
                    tee(bus, "template",
                        lambda out, seen=shapes: report_templates(seen,
                                                                  out=out))
            # None means the datagram held nothing this collector can read.
            # Testing the message itself would not do: one carrying only
            # templates or only option records is a normal thing to receive.
            if message is None:
                continue

            # The header carries the exporter and the version as well as the
            # timestamps, which is what lets a flow be turned into a record
            # from the header alone, here or minutes later on the way out of
            # the pause buffer.
            hdr = message.header
            # What the message knew and the header did not. The header is a
            # plain dict netflume hands over and does not keep, and the pause
            # buffer already carries it beside each held flow, so a flow
            # replayed minutes later still has all of this attached. Stamped
            # rather than passed alongside for exactly that reason: there is
            # no second place to carry it to.
            hdr["received"] = received
            hdr["sampling_rate"] = message.sampling_rate
            hdr["gap"] = message.gap
            hdr["datagram_bytes"] = len(data)
            hdr["flow_count"] = len(message.flows)

            for rec in message.flows:
                # Range a dynamic scale against every flow decoded, including
                # ones --external-only will hide, and before the flow is
                # painted so the biggest yet seen lands at the top of the ramp.
                scale.observe(rec.get("octets", rec.get("octets_total")))
                # Every decoded flow counts towards the report, shown or not.
                tally.add(rec, hdr)

                if not should_show(rec, args):
                    continue

                # Counted whether or not anybody is watching, which is the
                # whole point: a browser that disconnected while its tab was
                # hidden needs this to have gone on rising in its absence.
                shown_flows[0] += 1

                # The record goes wherever it is going before the display
                # is asked for anything, and it goes there whatever the space
                # key says. A sink something else is parsing is not pausable
                # and should not become so, and that is as true of a file
                # being tailed as it was of stdout: putting holds and drops
                # into it would break the very consumers it exists for. Built
                # once and handed on, so that a browser watching the same run
                # does not have an identical second one made underneath it.
                # The history is written first because the record carries the
                # row's number in it, which only the store can answer.
                out = None
                if records is not None or store.enabled(args):
                    out = flow_record(rec, hdr, resolver)

                if store.enabled(args):
                    ingest_id = flow_store.write(out)
                    out["_ingest_id"] = ingest_id

                if records is not None:
                    records.write(out)

                if json_stdout:
                    # stdout is carrying the records, so there is no table
                    # under them and the browser is the human view. The space
                    # key acts on it alone, through the same buffer the
                    # terminal path uses.
                    if bus.active:
                        if controls.paused:
                            controls.hold(rec, hdr, record=out)
                        else:
                            publish_flow(rec, hdr, record=out)
                elif controls.paused:
                    controls.hold(rec, hdr, record=out)
                else:
                    show(rec, hdr, record=out)

    except KeyboardInterrupt:
        pass
    finally:
        # Give the terminal back before anything else is printed: a shell left
        # in cbreak mode is as unwelcome as a stray scroll region.
        keyboard.stop()
        # The bar wipes its rows first and the header releases the margins
        # after, so the summary is written to a screen with nothing left
        # holding on to any part of it.
        bar.stop()
        sticky.stop()
        sock.close()
        if records is not None:
            records.close()
        # The session, saved as clean, before the store is closed: closing
        # is what commits it.
        if resume is not None:
            trouble = resume.save(clean=True)
            if trouble:
                print(f"{C.YELLOW}{trouble}{C.RESET}", file=sys.stderr)
        flow_store.close()
        resolver.shutdown()

        def report(out):
            write_summary(stats, tally, resolver, sequences, sampling, args,
                          controls.started, out=out)

        # Teed like the summary the s key prints, and for a better reason: a
        # browser that watched the whole session should not be missing the one
        # report that says how it went. Published before the server is told to
        # stop, so that the report is on its way out before anything starts
        # closing connections.
        #
        # Unless the session is being kept. Then the report is not how it went,
        # since it is going on after the restart, and a browser left open
        # would have the summary put in the middle of its table at every
        # restart, between flows that read as one session either side of it.
        # The terminal still gets it, which under a container is the log, and
        # the s key gives a browser one whenever it wants it.
        if resume is not None:
            report(sys.stderr)
        else:
            tee(bus, "summary", report)
        if web is not None:
            # Ordered rather than left to the daemon threads. server_close()
            # joins nothing, so without this the interpreter is free to exit
            # while a writer is halfway through the summary it was just handed.
            web.stop()
            # The server answered right up to that point, after the receive
            # loop's last turn, so whatever it refused since is reported here
            # rather than lost, along with anything counted and not shown.
            origin_reports.report(*web.take_origin_notices())
            origin_reports.flush()
