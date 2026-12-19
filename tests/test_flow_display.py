"""The direction arrow, names in place of addresses, and the mac line.

All three are decisions render() makes about one flow, so they are checked by
rendering one and reading the result rather than through the receive loop.
"""
import argparse
import io
import sys
from datetime import datetime

from harness import check, finish, plain
from netflume import tcp_flags_str

import nettail as main
from nettail.display import (
    ENDPOINT_INDENT,
    ENDPOINT_WIDTH,
    FLAGS_WIDTH,
    HEADER_LINE,
    StoredNames,
    extra_lines,
    flow_macs,
    render,
    row_cells,
    way,
)

HDR = {"exporter": "10.0.0.1", "unix_secs": 1755780000}


class Names:
    """A resolver that knows some of the addresses and none of the rest."""

    KNOWN = {"192.168.1.42": "macbook-pro", "140.82.114.4": "github"}

    def lookup(self, addr):
        return self.KNOWN.get(addr)


def flow(**over):
    rec = {"src_addr": "192.168.1.42", "dst_addr": "140.82.114.4",
           "src_port": 51234, "dst_port": 443, "proto": 6, "packets": 23,
           "octets": 4180, "tcp_flags": 0x1b}
    rec.update(over)
    return rec


def rows(rec, resolver=None, **flags):
    """The lines one flow prints, with the colour taken back off."""
    args = argparse.Namespace(verbose=False, json=False, named_hosts=False,
                              show_macs=False)
    for key, value in flags.items():
        setattr(args, key, value)
    buffer = io.StringIO()
    real, sys.stdout = sys.stdout, buffer
    try:
        render(rec, HDR, args, resolver, main.SizeScale())
    finally:
        sys.stdout = real
    return [plain(line) for line in buffer.getvalue().splitlines()]


# --- which way the flow went ------------------------------------------------
check("out to the internet points up", way("192.168.1.42", "140.82.114.4")[0] == "↑")
check("in from the internet points down", way("140.82.114.4", "10.0.1.5")[0] == "↓")
check("across the network gets the opposed pair",
      way("10.0.1.5", "192.168.1.42")[0] == "⇄")
check("multicast counts as being on this side",
      way("192.168.1.77", "224.0.0.251")[0] == "⇄")
check("so does link-local", way("169.254.1.1", "192.168.1.42")[0] == "⇄")
check("a local mark is not the same as no mark at all",
      way("10.0.1.5", "192.168.1.42")[0] != way("8.8.8.8", "1.1.1.1")[0])
check("two public addresses get no arrow rather than a wrong one",
      way("8.8.8.8", "1.1.1.1")[0] == " ")
check("nor does a flow with an end missing", way(None, "8.8.8.8")[0] == " "
      and way("8.8.8.8", None)[0] == " ")
check("an unreadable address gets no arrow", way("not-an-address", "8.8.8.8")[0] == " ")
check("the two internet arrows are coloured alike",
      way("192.168.1.42", "8.8.8.8")[1] == way("8.8.8.8", "192.168.1.42")[1])
check("and a local conversation is quieter than either",
      way("10.0.1.5", "192.168.1.42")[1] != way("10.0.1.5", "8.8.8.8")[1])

# --- the arrow reaches the rendered row -------------------------------------
line = rows(flow())[0]
check("the arrow is on the row", "↑" in line, repr(line))
check("the header leaves it a column with no name",
      "SOURCE" in HEADER_LINE and "DESTINATION" in HEADER_LINE
      and HEADER_LINE.index("DESTINATION") - HEADER_LINE.index("SOURCE")
      == ENDPOINT_WIDTH + 3, HEADER_LINE)

# --- header, flow row and mac row agree where the columns start -------------
macs = rows(flow(src_mac="a4:83:e7:1c:9d:02", dst_mac="24:5a:4c:88:10:ff"),
            show_macs=True)
check("the mac line is printed under the flow", len(macs) == 2, repr(macs))
flow_row, mac_row = macs
for name, text, first, second in (
        ("the header", HEADER_LINE, "SOURCE", "DESTINATION"),
        ("the flow row", flow_row, "192.168.1.42", "140.82.114.4"),
        ("the mac row", mac_row, "a4:83", "24:5a")):
    check("%s starts source where the others do" % name,
          text.index(first) == ENDPOINT_INDENT,
          "%d, wanted %d" % (text.index(first), ENDPOINT_INDENT))
    check("%s starts destination where the others do" % name,
          text.index(second) == ENDPOINT_INDENT + ENDPOINT_WIDTH + 3,
          "%d, wanted %d" % (text.index(second),
                             ENDPOINT_INDENT + ENDPOINT_WIDTH + 3))

# --- p: the mac line only where there is a mac to show ----------------------
check("no mac line until the key is pressed",
      len(rows(flow(src_mac="a4:83:e7:1c:9d:02"))) == 1)
check("no mac line for an exporter that sends none",
      len(rows(flow(), show_macs=True)) == 1, repr(rows(flow(), show_macs=True)))
one_sided = rows(flow(src_mac="a4:83:e7:1c:9d:02"), show_macs=True)
check("one mac is enough to draw the line", len(one_sided) == 2)
check("and the end without one is marked rather than left blank",
      one_sided[1].rstrip().endswith("-"), repr(one_sided[1]))
check("the egress elements are used when the ingress ones are absent",
      flow_macs({"post_src_mac": "aa:bb", "post_dst_mac": "cc:dd"})
      == ("aa:bb", "cc:dd"))
check("the ingress elements win when both arrived",
      flow_macs({"src_mac": "11:22", "post_src_mac": "aa:bb"})[0] == "11:22")

# --- n: a name in place of an address ---------------------------------------
plain_row = rows(flow(), Names())[0]
check("the address leads and the name follows it",
      "192.168.1.42:51234 (macbook-pro)" in plain_row, repr(plain_row))

named_row = rows(flow(), Names(), named_hosts=True)[0]
check("the name stands in for the address", "macbook-pro:51234" in named_row,
      repr(named_row))
check("and is not repeated in brackets after itself",
      "(macbook-pro)" not in named_row, repr(named_row))
check("the service name is still carried", "github:443/https" in named_row,
      repr(named_row))

unknown = rows(flow(src_addr="10.9.9.9"), Names(), named_hosts=True)[0]
check("an address that answered to nothing is still an address",
      "10.9.9.9:51234" in unknown, repr(unknown))

check("with no resolver at all the row is unchanged",
      rows(flow(), None, named_hosts=True)[0] == rows(flow(), None)[0])

# --- the columns hold their width whatever is in them -----------------------
widths = {len(rows(rec, Names(), named_hosts=named)[0].rstrip())
          for named in (False, True)
          for rec in (flow(), flow(src_addr="10.9.9.9"),
                      flow(dst_addr="224.0.0.251"))}
check("every row is laid out on the same grid", len(widths) <= 2, str(widths))

# --- the flags width is netflume's, and this is what holds it there --------
#
# COLUMNS gives FLAGS no width, because on a terminal it is last and nothing
# is padded against it. The browser's table has to size every column it
# draws, so FLAGS_WIDTH stands in, and it is taken from the string netflume
# actually produces rather than counted off a screen. A release that added a
# flag or dropped one would otherwise leave the column a character out with
# nothing failing to say so: the cells would still be right and the heading
# above them would sit over the wrong place.
#
# Every flag set and none of them, because the string is meant to be the
# same width either way. That is what makes it sortable, and it is the whole
# reason a single width is the right thing to send.
check("the flags width is what netflume writes with nothing set",
      FLAGS_WIDTH == len(tcp_flags_str(0)), str(FLAGS_WIDTH))
check("and with every flag set, the string being fixed width",
      FLAGS_WIDTH == len(tcp_flags_str(0xFF)),
      repr(tcp_flags_str(0xFF)))
check("and it is a width, not a zero standing in for one", FLAGS_WIDTH > 0,
      str(FLAGS_WIDTH))

# An exporter that sent no flags at all gets an empty cell rather than a row
# of dots, which is a different thing from every flag being clear, so the
# width above is what the column is sized to and not what every cell holds.
check("an exporter that sent no flags at all says nothing",
      tcp_flags_str(None) == "", repr(tcp_flags_str(None)))

# --- a stored row keeps its own time and its own names ----------------------
OLD = 1755780000 - 3 * 86400          # three days before HDR's export time
v9 = flow(first_switched=1000, last_switched=2000)
old_hdr = {"exporter": "192.0.2.254", "unix_secs": OLD, "sys_uptime": 46000}
stored_args = argparse.Namespace(verbose=False, json=False, named_hosts=False,
                                 show_macs=False)
stamp = datetime.fromtimestamp(OLD - 45).strftime("%H:%M:%S")
cells = row_cells(v9, old_hdr, stored_args, None, main.SizeScale(),
                  when=OLD - 45.0)
check("a stored row prints the time it was given",
      cells[0][0].startswith(stamp), cells[0][0])
cells = row_cells(v9, old_hdr, stored_args, None, main.SizeScale())
check("and without one falls back, as a live row does",
      cells[0][0].strip() != "", cells[0][0])

names = StoredNames({"src_addr": "192.0.2.7", "dst_addr": "198.51.100.9",
                     "src_host": "laptop"})
check("a stored name is answered for its own address",
      names.lookup("192.0.2.7") == "laptop")
check("no name where none was stored", names.lookup("198.51.100.9") is None)
check("and none for an address the flow never had",
      names.lookup("203.0.113.1") is None)
check("a record from before names were kept draws without one",
      StoredNames({"src_addr": "192.0.2.7"}).lookup("192.0.2.7") is None)

# --- a flow's names are kept for the addresses its row draws ----------------
#
# An exporter that sends only post-NAT addresses has nothing under the raw
# names, and the row, the index and StoredNames all ask `flow_endpoints`.
# Looked up by the raw names, such a flow was stored with no name and no
# country, and its searched row showed addresses where its live row showed
# names.


class DocNames:
    """A resolver that knows the two documentation addresses below."""

    KNOWN = {"192.0.2.7": "laptop.example", "198.51.100.9": "server.example"}

    def lookup(self, addr):
        return self.KNOWN.get(addr)


nat_only = {"post_nat_src_addr": "192.0.2.7", "post_nat_dst_addr": "198.51.100.9",
            "src_port": 51234, "dst_port": 443, "proto": 6, "packets": 2,
            "octets": 120}
real_country_of = main.cli.country.country_of
main.cli.country.country_of = {"192.0.2.7": "ZZ", "198.51.100.9": "YY"}.get
try:
    kept = main.cli.flow_record(nat_only, {"exporter": "192.0.2.254",
                                           "version": 10, "unix_secs": OLD},
                                DocNames())
finally:
    main.cli.country.country_of = real_country_of
check("a post-NAT-only flow keeps the names of the addresses it draws",
      (kept.get("src_host"), kept.get("dst_host"))
      == ("laptop.example", "server.example"), repr(kept))
check("and their countries",
      (kept.get("src_country"), kept.get("dst_country")) == ("ZZ", "YY"),
      repr(kept))
check("and its raw address fields are left as they arrived",
      "src_addr" not in kept and "dst_addr" not in kept, repr(kept))
stored_names = StoredNames(kept)
check("so a search draws its names from the stored record",
      stored_names.lookup("192.0.2.7") == "laptop.example"
      and stored_names.lookup("198.51.100.9") == "server.example")

# --- a stored row's v line is the live row's --------------------------------
#
# The v key writes the fields a row has no column for. A live row is drawn from
# the decoded record, and a stored row from the dictionary `flow_record` built
# for --json, which adds the exporter, the times, the names and the countries,
# and the store's ingest id beside them. Every one of those was printed under a
# stored row, replayed, scrolled back to or searched for, where the same flow
# live printed only its own fields.

verbose = argparse.Namespace(verbose=True, show_macs=False)
decoded = {"src_addr": "192.0.2.7", "dst_addr": "198.51.100.9",
           "src_port": 51234, "dst_port": 443, "proto": 6, "packets": 2,
           "octets": 120, "first_switched": 1000, "last_switched": 2000,
           "flow_end_reason": 3}
main.cli.country.country_of = {"192.0.2.7": "ZZ", "198.51.100.9": "YY"}.get
try:
    as_stored = main.cli.flow_record(
        decoded, {"exporter": "192.0.2.254", "version": 10, "unix_secs": OLD,
                  "received": OLD + 0.5, "domain": 7, "sequence": 40},
        DocNames())
finally:
    main.cli.country.country_of = real_country_of
as_stored["_ingest_id"] = 4182
check("the stored record carries what flow_record and the store add",
      {"_exporter", "_received", "_ingest_id", "src_host",
       "src_country"} <= set(as_stored), repr(sorted(as_stored)))
check("and a stored row's v line is the live row's",
      [plain(line) for line in extra_lines(as_stored, verbose)]
      == [plain(line) for line in extra_lines(decoded, verbose)],
      repr([plain(line) for line in extra_lines(as_stored, verbose)]))

finish("flow display")
