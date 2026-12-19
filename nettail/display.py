"""Laying one flow out as a line of text.
"""

from datetime import datetime

from netflume import (
    FLOW_END_REASON,
    PROTO_NAMES,
    addr_kind,
    flow_duration,
    flow_endpoints,
    flow_timestamp,
    tcp_flags_str,
)

from .colour import C
from .country import mark as country_mark
from .services import service_name
from .values import human_bytes, human_count


def proto_colour(name):
    """The colour a protocol is shown in.

    Built when it is asked for rather than at import, so that disabling colour
    later still takes effect: C.disable() blanks the codes on the class, and a
    dictionary built early would still be holding the originals.
    """
    return {"TCP": C.GREEN, "UDP": C.YELLOW,
            "ICMP": C.MAGENTA, "ICMP6": C.MAGENTA}.get(name, C.GREY)


def address_colour(addr):
    """Cyan for a public address, blue for a local one, grey for the rest.

    Looked up when it is needed rather than held in a table, so that disabling
    colour after import still takes effect.

    Here rather than beside the traffic summary that first wanted it, because
    the details dialog paints an address too and two mappings for one question
    would be two things to drift apart. It is not what a flow row does with
    the DESTINATION column, which has a reading of its own written on
    `row_cells`: that column is about which end of one flow is worth looking
    at, and this is about what an address is.
    """
    kind = addr_kind(addr) if addr else "unknown"
    if kind == "public":
        return C.CYAN
    if kind == "private":
        return C.BLUE
    return C.GREY


def endpoint(addr, port, proto, width, resolver=None, named=False):
    """Render "ip:port/service (hostname)", trimmed to fit width.

    The service name rides on the port it describes, so the parentheses always
    mean "resolved hostname" and nothing else. The hostname is kept in
    preference to the service name when space is tight.

    With `named` set, which is what the n key turns on, a host that answered
    to a name is shown by that name instead of by its address, and the
    parentheses go with the address they were explaining. An address that
    answered to nothing is still an address, so a column under the n key is a
    mixture, and deliberately so: the alternative is hiding the hosts nothing
    is known about behind a blank, which are the ones worth noticing.

    A public address carries its country after all of that and in front of
    anything in brackets, when `--country` asked for one and a database had an
    answer. After, because a flag wedged between an address and its port would
    break up the one thing on the row that is read as a unit; in front of the
    brackets, because those mean "resolved hostname" and nothing else. It
    rides on the address rather than on the name for the same reason the
    service name rides on the port: it describes what it sits beside, and
    under the n key the name has taken the address's place and is describing
    the same host.
    """
    if addr is None:
        return "-".ljust(width)
    stem = f"[{addr}]" if ":" in str(addr) else str(addr)
    if port:
        stem = f"{stem}:{port}"

    svc = service_name(port, proto)
    host = resolver.lookup(addr) if resolver else None

    if named and host:
        stem = f"{host}:{port}" if port else host
    base = f"{stem}/{svc}" if svc else stem

    # On both, so that dropping the service name below to make room keeps the
    # country. Empty for every address on this network and for every run that
    # did not ask, which is what leaves the arithmetic under it as it was.
    marker = country_mark(addr)
    stem, base = stem + marker, base + marker

    if named and host:
        if len(base) > width:
            base = stem
    elif host:
        candidate = f"{base} ({host})"
        if len(candidate) > width:
            # Drop the service name first, the hostname matters more.
            base = stem
            candidate = f"{base} ({host})"
        if len(candidate) <= width:
            base = candidate
        else:
            # Still does not fit. Trim the hostname rather than lose it,
            # provided enough room remains to stay readable.
            room = width - len(base) - 3
            if room >= 6:
                base = f"{base} ({host[:room - 1]}…)"

    if len(base) > width:
        base = base[:width - 1] + "…"
    return base.ljust(width)


TIME_WIDTH = 12
EXPORTER_WIDTH = 15
PROTO_WIDTH = 6
ENDPOINT_WIDTH = 40
WAY_WIDTH = 1            # the arrow between the two endpoints
PKTS_WIDTH = 7
BYTES_WIDTH = 8
DUR_WIDTH = 7

# Every column, in the order a row prints them: the heading, how wide it is,
# which way its contents sit in that width, and how many spaces come before it.
#
# The only place the columns are written down. `HEADER_LINE` is built from this
# rather than typed out beside it, and so is the indent a continuation line
# needs, so that widening a column cannot leave either one place out. The web
# interface asks for the headings and the alignments over the wire and builds
# its own table head from them, which is why the alignment is recorded here as
# data rather than left implicit in a format string: a browser cannot read an
# f-string, and a second list of column names is a second thing to go stale.
#
# FLAGS has no width because it is last and its contents are short; nothing is
# padded against it. The two spaces in front of it are the one irregular gap in
# the row, which is why the gap is part of the table instead of assumed to be
# one space everywhere.
COLUMNS = (
    ("TIME", TIME_WIDTH, "<", 0),
    ("EXPORTER", EXPORTER_WIDTH, "<", 1),
    ("PROTO", PROTO_WIDTH, "<", 1),
    ("SOURCE", ENDPOINT_WIDTH, "<", 1),
    ("", WAY_WIDTH, "<", 1),
    ("DESTINATION", ENDPOINT_WIDTH, "<", 1),
    ("PKTS", PKTS_WIDTH, ">", 1),
    ("BYTES", BYTES_WIDTH, ">", 1),
    ("DUR", DUR_WIDTH, ">", 1),
    ("FLAGS", 0, "<", 2),
)

# What FLAGS is worth in a table, which is not what COLUMNS gives it.
# COLUMNS says nothing, and rightly: on a terminal the column is last and
# nothing is padded against it, so a width would buy trailing spaces and no
# alignment. A table has to size every column it draws, and the browser's
# is the one that does, so the number is asked of the string netflume
# actually produces rather than counted off a screen. One character per
# flag bit, a dot for each bit the exporter did not set, and the same eight
# whatever the flags were.
FLAGS_WIDTH = len(tcp_flags_str(0))


def web_columns():
    """The columns as a browser is told them, in the greeting and in every
    search answer.

    Built here rather than at either caller, so that the live page and the
    search page lay their tables out from one list: two copies would be two
    things to keep in step, and a page drawn from the stale one would be
    silently a column out.
    """
    return [{"name": name, "align": align,
             # A column wide enough on a terminal to hold an address, a port,
             # a service and a hostname is the one that can be long enough to
             # push a table wider than the window. Said here rather than
             # worked out in the page, which would mean naming the columns
             # over there and having two lists to keep in step.
             "wrap": width >= ENDPOINT_WIDTH,
             # What the page lays the column out at, so that a width lives in
             # one file and not in two. FLAGS is the only column COLUMNS gives
             # no width, because a terminal pads nothing against it, and a
             # table has to size it anyway: hence the fallback rather than a
             # zero the page would have to interpret.
             "width": width or FLAGS_WIDTH}
            for name, width, align, _gap in COLUMNS]


HEADER_LINE = "".join(
    " " * gap + format(name, "%s%d" % (align, width))
    for name, width, align, gap in COLUMNS
)

# Where the SOURCE column begins, which is where a continuation line has to
# start to sit under it. Counted rather than written down, so that widening a
# column above cannot leave the line beneath it one place out.
ENDPOINT_INDENT = sum(
    width + gap
    for name, width, _align, gap in COLUMNS[:[c[0] for c in COLUMNS].index("SOURCE")]
) + 1

# Multicast and link-local count as being on this side of the router. A flow to
# 224.0.0.251 never went anywhere near the internet, whatever else is true of
# the address, and the arrow is about which side of the boundary each end sat.
LOCAL_KINDS = ("private", "multicast", "special")


def way(src, dst):
    """Which way a flow crossed the boundary: the arrow, and its colour.

    Down for something arriving from the internet, up for something leaving
    for it, and a pair of opposed arrows for a conversation that stayed on the
    network.

    The pair rather than a single left-right arrow: one arrow has to fit two
    heads and a shaft across a single cell, and a console that gives it no more
    width than a letter renders it as a smudge. Stacking two spreads the same
    detail down the cell instead, where there is room, which is the same reason
    the up and down arrows read cleanly. It is drawn dimmed, since local
    chatter is most of what crosses the screen and should recede far enough to
    let a crossing stand out of it.

    That is the way round a router's own dashboard draws it, where a download
    points down, and it is also the way round a network diagram is drawn, with
    the internet above and everything here below it. Read the column as
    pointing at where the flow went: out and up to the internet, or down off it
    and on to something here. Whichever way it is drawn, it wants to be the
    same way round everywhere, so this is the one place the mapping is written
    down.

    Anything that fits none of the three gets a blank rather than a guess,
    whether that is a flow between two public addresses or an end that could
    not be read. An arrow pointing the wrong way is worse than no arrow.
    """
    if not src or not dst:
        return " ", C.GREY
    src_kind, dst_kind = addr_kind(src), addr_kind(dst)
    src_local, dst_local = src_kind in LOCAL_KINDS, dst_kind in LOCAL_KINDS
    if src_kind == "public" and dst_local:
        return "↓", C.CYAN
    if src_local and dst_kind == "public":
        return "↑", C.CYAN
    if src_local and dst_local:
        return "⇄", C.DIM
    return " ", C.GREY


def flow_macs(rec):
    """The two hardware addresses on a flow, either of which may be missing.

    An exporter that reports MACs at all may report them under the ingress
    elements or the egress ones, and a UniFi gateway is as likely to send one
    pair as the other. Whichever arrived is the one worth showing.

    Which pair arrived decides what the second one means, and it is not what a
    reader expects. The ingress pair describes the frame as the exporter took
    it in, so on a routed flow the destination is the exporter's own inbound
    interface and never the far machine: a gateway shows one such address per
    port it exports from, however many hosts are behind it. The egress pair is
    written on the way out and its destination is the next hop, which is the
    far machine only where the far machine is on the segment the frame left
    by. An exporter sending only the ingress pair cannot answer the question
    the destination column appears to be asking, and the README says so where
    the p key is described.
    """
    src = rec.get("src_mac") or rec.get("post_src_mac")
    dst = rec.get("dst_mac") or rec.get("post_dst_mac")
    return src, dst


class StoredNames:
    """Hostnames for one stored flow, answered from the record itself.

    A search draws rows from a store that may be days old, and what a resolver
    says now is not what the live row said then. The record keeps the names
    that were drawn, as `src_host` and `dst_host`, so this answers those and
    stands where `row_cells` expects a resolver. It never asks one: an address
    the flow did not have, and a record from before names were kept, answer
    None and the row draws the address alone.
    """

    def __init__(self, record):
        src, dst = flow_endpoints(record)
        self.names = {}
        if src and record.get("src_host"):
            self.names[src] = record["src_host"]
        if dst and record.get("dst_host") and dst not in self.names:
            self.names[dst] = record["dst_host"]

    def lookup(self, addr):
        return self.names.get(addr)


def row_cells(rec, hdr, args, resolver, scale, endpoint_width=None, when=None):
    """One flow as its cells, each of them plain and painted.

    The plain half is the text a reader sees, padded to its column's width. The
    painted half is that same text with the escape codes around it. Both are
    handed back because a column is padded to what is seen and escape codes are
    not seen, which is the arithmetic every caller would otherwise have to
    repeat.

    Split out of `render` because the browser needs these cells too, and
    because it must not compute them for itself. A service name comes from the
    system services database, and no amount of care in a page could reproduce
    what a particular machine calls port 5353. The same goes, less dramatically,
    for the protocol names, the size ramp and the arrow: two implementations of
    those would be two things to drift apart. So there is one, and it is here.

    `endpoint_width` widens the two endpoint columns for a caller that is not
    a terminal. Forty characters is what a terminal needs to hold an address, a
    port, a service name and a hostname beside each other, and it is why a long
    name arrives trimmed with an ellipsis. A browser has no such limit and
    should not inherit the trim, so it asks for more room and lays the result
    out itself.

    `when` is a unix time to print in the TIME cell, for a row read back out
    of the store. The export time a header carries is when the datagram left
    the exporter, and a flow's own time sits before it, so a stored row drawn
    from its header alone would show a different clock than the live row did.
    The store keeps the time the live row showed and the caller hands it over.
    None keeps `flow_timestamp`, which is what a live row asks.
    """
    width = ENDPOINT_WIDTH if endpoint_width is None else endpoint_width
    proto = rec.get("proto")
    proto_name = PROTO_NAMES.get(proto, str(proto) if proto is not None else "?")

    src, dst = flow_endpoints(rec)
    sport = rec.get("src_port")
    dport = rec.get("dst_port")

    ts = flow_timestamp(rec, hdr) if when is None else when
    tstr = datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3]

    pkts = rec.get("packets", rec.get("packets_total"))
    octets = rec.get("octets", rec.get("octets_total"))

    # The width has to be applied before the colour: escape codes are not
    # printable, but str.format counts them.
    bytes_plain = f"{human_bytes(octets):>{BYTES_WIDTH}}"
    bytes_cell = scale.paint(bytes_plain, octets)

    dur = flow_duration(rec)
    dur_str = f"{dur:.2f}s" if dur is not None else "-"

    flags = tcp_flags_str(rec.get("tcp_flags")) if proto == 6 else ""

    dkind = addr_kind(dst) if dst else "unknown"
    if dkind == "public":
        dst_col = C.CYAN
    elif dkind == "multicast":
        dst_col = C.GREY
    else:
        dst_col = C.DIM

    proto_col = proto_colour(proto_name)
    named = bool(getattr(args, "named_hosts", False))
    arrow, arrow_col = way(src, dst)

    time_plain = f"{tstr:<{TIME_WIDTH}}"
    exporter_plain = f"{hdr['exporter']:<{EXPORTER_WIDTH}}"
    proto_plain = f"{proto_name:<{PROTO_WIDTH}}"
    src_plain = endpoint(src, sport, proto, width, resolver, named)
    dst_plain = endpoint(dst, dport, proto, width, resolver, named)
    pkts_plain = f"{human_count(pkts):>{PKTS_WIDTH}}"
    dur_plain = f"{dur_str:>{DUR_WIDTH}}"

    # In COLUMNS order. The source column is deliberately uncoloured: it is the
    # end a reader already knows something about, and colouring both ends would
    # leave neither of them standing out.
    return [
        (time_plain, f"{C.GREY}{time_plain}{C.RESET}"),
        (exporter_plain, f"{C.GREY}{exporter_plain}{C.RESET}"),
        (proto_plain, f"{proto_col}{proto_plain}{C.RESET}"),
        (src_plain, src_plain),
        (arrow, f"{arrow_col}{arrow}{C.RESET}"),
        (dst_plain, f"{dst_col}{dst_plain}{C.RESET}"),
        (pkts_plain, pkts_plain),
        (bytes_plain, bytes_cell),
        (dur_plain, dur_plain),
        (flags, f"{C.DIM}{flags}{C.RESET}"),
    ]


# What `flow_record` adds to a decoded record beyond its underscored keys, in
# the order it writes them. Named once here so that the builder writes exactly
# these and `extra_lines` leaves exactly these out: a stored row is drawn from
# that dictionary rather than from the decoded record, and a fifth name added
# in one place and not the other would be printed under every stored row.
ADDED_FIELDS = ("src_host", "dst_host", "src_country", "dst_country")


def extra_lines(rec, args):
    """The lines that go under one flow's row, finished and painted.

    Two keys put a line under a row: p writes the hardware addresses and v
    writes every field the row had no column for. Both used to be written
    inside `render`, which is the terminal's path and only ever the
    terminal's, so a browser was handed the cells `row_cells` builds and
    nothing else. Pressing either key moved the console and left the page
    exactly as it was, whichever view the key was pressed from.

    Built here for the reason `row_cells` is built where it is: one place
    decides what a line says and both views read it. A page could not work
    either line out for itself in any case, since the fields are whatever the
    decoder put in the record and the names are its names.

    The indent is the terminal's, and it travels rather than being taken off
    for the browser. It is the character offset of the SOURCE column, the
    font at both ends is monospace, and a style threaded through here so the
    two views could disagree about it is the thing this module is arranged to
    avoid.
    """
    lines = []

    if getattr(args, "show_macs", False):
        src_mac, dst_mac = flow_macs(rec)
        # Nothing at all rather than a row of dashes: an exporter that does not
        # send MACs would otherwise double the height of the display to say so
        # once per flow. v5 never carries them, and plenty of v9 exporters
        # leave the elements out.
        if src_mac or dst_mac:
            lines.append(f"{' ' * ENDPOINT_INDENT}"
                         f"{C.DIM}{src_mac or '-':<{ENDPOINT_WIDTH}}{C.RESET} "
                         f"{' ' * WAY_WIDTH} "
                         f"{C.DIM}{dst_mac or '-'}{C.RESET}")

    if getattr(args, "verbose", False):
        # The fields the row has columns for, and what `flow_record` added to
        # the record a stored row is drawn from. Underscored keys are the
        # collector's bookkeeping and netflume reserves the prefix so that no
        # information element can ever be named with it, so leaving them all
        # out costs a live row nothing and gives a stored row the live row's
        # line.
        skip = {"src_addr", "dst_addr", "src_port", "dst_port", "proto",
                "packets", "octets", "tcp_flags", *ADDED_FIELDS}
        extras = []
        for k, v in sorted(rec.items()):
            if k in skip or k.startswith("_") or v in (None, 0, ""):
                continue
            if k == "flow_end_reason":
                v = FLOW_END_REASON.get(v, v)
            extras.append(f"{k}={v}")
        if extras:
            lines.append(f"    {C.GREY}{'  '.join(extras)}{C.RESET}")

    return lines


def filter_terms(rec, resolver=None):
    """What a browser's filter box may match one flow against.

    Each end's address, its port, the service name that port has and the
    hostname the address answered to, for whichever of those there is. Built
    here for the reason the cells are: a service name is whatever this
    machine's services database calls the port, and nothing but the program
    that drew the row can say what the row could have shown.

    The same questions `endpoint` asks, asked the same way, so that a term
    matches a flow exactly when the row drawn for it could have shown that
    term. A port of 0 is left out for that reason: the row does not print one.
    So is the whole of an end with no address, port and service name
    included, because `endpoint` draws that end as a dash and nothing else,
    and a v9 or IPFIX record can carry transport fields with no address to
    go with them. Nothing is folded here. `Feed.flow` folds these and `Client.set_term`
    folds the term, both with `casefold`, so the comparison has one place on
    each side that decides what a capital is and neither of them is this.
    """
    proto = rec.get("proto")
    terms = []
    for addr, port in zip(flow_endpoints(rec),
                          (rec.get("src_port"), rec.get("dst_port")), strict=True):
        if addr is None:
            continue
        for term in (addr, str(port) if port else None,
                     service_name(port, proto),
                     resolver.lookup(addr) if resolver and addr else None):
            if term and term not in terms:
                terms.append(term)
    return terms


def render(rec, hdr, args, resolver, scale):
    cells = row_cells(rec, hdr, args, resolver, scale)
    # Every cell arrives padded to its own column, so the row is the painted
    # halves with the gaps from the table between them and nothing else.
    print("".join(" " * column[3] + painted
                  for column, (_plain, painted) in zip(COLUMNS, cells, strict=True)))

    for line in extra_lines(rec, args):
        print(line)
